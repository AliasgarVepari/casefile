"""Builds the world and runs its background tasks for the lifetime of the app."""

import asyncio
import logging
import random
from collections.abc import Coroutine, Mapping
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from app.agent.llm.base import LLMClient
from app.agent.llm.claude import ClaudeKeys
from app.agent.llm.deepseek import DeepSeekKeys
from app.agent.llm.gemini import GeminiClient, GeminiKeys
from app.agent.llm.openai_responses import OpenAIKeys
from app.agent.llm.replay import ReplayLLM
from app.agent.llm.throttle import Throttled
from app.agent.loop import Investigator, Limits
from app.agent.tools import InvestigationTools
from app.agent.validator import CaseValidator
from app.bus import InMemoryBus
from app.cases.agents import Agents, DailyBudget
from app.cases.queue import AgentMode, InvestigationQueue, QueueConfig
from app.cases.review import Reviews
from app.cases.visitor_keys import KeyedModels, KeyProvider, KeyState, VisitorKeys
from app.config import Settings
from app.detection import Detector
from app.detection.worker import DetectionWorker
from app.domain.ids import IdGenerator
from app.domain.market import PriceSource
from app.learning.collected import CollectedWriter
from app.learning.drafts import LessonDrafter
from app.learning.memory import MemoryLookup, MemoryStore
from app.learning.seed import frozen_seed, load_seed
from app.learning.similarity import MemoryConfig
from app.learning.writer import MemoryWriter
from app.market import DerivConfig, MarketFeed, PriceBook, fallback_specs
from app.market.deriv import Connect, open_websocket
from app.metrics import Metrics, MetricsWorker
from app.simulator import AccountFactory, BackgroundTraffic, TrafficConfig, World
from app.simulator.ground_truth import GroundTruthStore
from app.simulator.scenarios import TOP_LEVEL, ScenarioConfig, ScenarioDirector
from app.simulator.scenarios.recorded import RecordedScenario
from app.simulator.scenarios.recorded import load as load_recorded_scenarios
from app.store import (
    AccountStore,
    ActionStore,
    CaseStore,
    Database,
    EventStore,
    FlagStore,
    TickStore,
)
from app.store.writer import FlagWriter, StoreWriter, TickWriter

if TYPE_CHECKING:
    from app.console import Console

logger = logging.getLogger(__name__)


class WorldStatus(BaseModel):
    accounts: int
    events_stored: int
    # Over the last ten seconds.
    events_per_second: float
    ticks_stored: int
    # "live", "simulated", or null while no price has arrived yet.
    price_source: PriceSource | None
    # The symbols being priced by that source right now.
    symbols: list[str]
    scenarios_running: int
    # Scenario levels: the run's current one, how many there are, and how many more scenarios
    # until the next (null at the top, or when the level is fixed).
    scenario_level: int = 1
    scenario_levels: int = 1
    next_level_in: int | None = None
    flags_open: int
    # Who investigates new cases: "live" (the real model), "recorded" (replays of recorded
    # runs), "scripted" (the test fake) or "off" (nobody).
    agent: AgentMode
    model: str | None
    # Why the live model is not investigating, when it is not.
    agent_note: str | None = None
    # Live investigations left today, on the site's own key.
    live_budget_left: int | None = None
    # Whether a visitor may lend the site their own model key, the providers it may be for,
    # how many investigations one key pays for, and how many keys are lent now.
    visitor_keys_allowed: bool = False
    visitor_key_providers: list[KeyProvider] = []
    visitor_key_investigations: int = 0
    visitor_keys: int = 0
    # Whether live investigations are being paid for by a visitor's key right now.
    on_visitor_key: bool = False
    # About the key of the visitor reading this stream. Never set for anyone else.
    your_key: KeyState | None = None
    # Case files by status.
    cases: dict[str, int]


def _report_crash(task: asyncio.Task[None]) -> None:
    if not task.cancelled() and task.exception() is not None:
        logger.error("background task %s died", task.get_name(), exc_info=task.exception())


def build_llm(settings: Settings, *, max_wait_s: float = 15.0) -> LLMClient | None:
    """The configured model, behind our per-minute cap, or None without an API key. A request
    that would wait more than `max_wait_s` for a slot under the cap is refused as rate limited."""
    if settings.llm_provider != "gemini" or settings.gemini_api_key is None:
        return None
    key = settings.gemini_api_key.get_secret_value()
    if not key:
        return None
    client = GeminiClient(key, settings.llm_model, timeout_s=settings.llm_request_timeout_s)
    return Throttled(client, settings.llm_requests_per_minute, max_wait_s=max_wait_s)


def visitor_models(
    settings: Settings, *, max_wait_s: float = 15.0
) -> dict[str, KeyedModels] | None:
    """The providers a visitor's own key may be for, by the ID the page sends, each key's
    client behind our per-minute cap; or None when the site does not take them. The first is
    the one assumed when a visitor names none."""
    if not settings.visitor_keys_enabled:
        return None

    def capped(client: LLMClient) -> LLMClient:
        return Throttled(client, settings.llm_requests_per_minute, max_wait_s=max_wait_s)

    timeout_s = settings.llm_request_timeout_s
    models: dict[str, KeyedModels] = {}
    if settings.llm_provider == "gemini":
        models["gemini"] = GeminiKeys(settings.llm_model, timeout_s=timeout_s, wrap=capped)
    models["openai"] = OpenAIKeys(settings.openai_model, timeout_s=timeout_s, wrap=capped)
    models["anthropic"] = ClaudeKeys(settings.anthropic_model, timeout_s=timeout_s, wrap=capped)
    models["deepseek"] = DeepSeekKeys(settings.deepseek_model, timeout_s=timeout_s, wrap=capped)
    return models


def build_visitor_keys(
    settings: Settings, models: Mapping[str, KeyedModels] | None = None
) -> VisitorKeys:
    return VisitorKeys(
        models or visitor_models(settings),
        investigations=settings.visitor_key_investigations,
        most=settings.visitor_keys_max,
        pause_s=settings.live_pause_after_refusal_s,
    )


class Runtime:
    def __init__(
        self,
        settings: Settings,
        *,
        connect: Connect = open_websocket,
        llm: LLMClient | None = None,
        metrics: Metrics | None = None,
        budget: DailyBudget | None = None,
        visitor_keys: VisitorKeys | None = None,
        console: "Console | None" = None,
    ) -> None:
        """`llm` replaces the configured model (tests pass a scripted one). `metrics`,
        `budget` and `visitor_keys` outlive the world, so a reset neither clears counters nor
        refills the budget, and the keys visitors lent stay with their connections."""
        self.settings = settings
        self.metrics = metrics or Metrics()
        self.budget = budget or DailyBudget(settings.daily_investigation_budget)
        self.visitor_keys = visitor_keys or VisitorKeys(None)
        # Playbooks, lesson drafts and settings, shared by every world. None: no console.
        self.console = console
        self._connect = connect
        self._llm = llm
        self._producers: list[asyncio.Task[None]] = []
        self._consumers: list[asyncio.Task[None]] = []
        self._helpers: list[asyncio.Task[None]] = []
        self.collected_writer: CollectedWriter | None = None
        # Told to the page when this world's stream ends (a reset sets its own reason).
        self.ended_because = "the server is restarting"

    async def start(self) -> None:
        settings = self.settings
        rng = random.Random(settings.seed)

        # Every start is a new world: old events would not match the new population.
        self.db = Database(settings.database_path)
        await self.db.create_schema(fresh=True)
        self.events = EventStore(self.db)
        self.accounts = AccountStore(self.db)
        self.ticks = TickStore(self.db)
        self.flags = FlagStore(self.db)
        self.cases = CaseStore(self.db)
        self.actions = ActionStore(self.db)
        # The answers, kept apart from everything detection and the agent can reach.
        self.ground_truth = GroundTruthStore(self.db)
        await self.ground_truth.create_schema(fresh=True)

        self.bus = InMemoryBus()
        # Consumers subscribe before any producer starts, so nothing is published unheard.
        self.writer = StoreWriter(self.bus, self.events, self.accounts)
        self.tick_writer = TickWriter(self.bus, self.ticks, retention_s=settings.tick_retention_s)
        self.flag_writer = FlagWriter(self.bus, self.flags)
        self.metrics_worker = MetricsWorker(self.bus, self.metrics)
        self.memory: MemoryStore | None = None
        self.memory_lookup: MemoryLookup | None = None
        memory: MemoryLookup | None = None
        self.memory_writer: MemoryWriter | None = None
        if settings.memory_enabled:
            self.memory = MemoryStore(settings.learning_path)
            await self.memory.create_schema()
            seeded = await load_seed(self.memory, settings.memory_seed_path)
            if seeded:
                logger.info("memory started from the seed: %d past cases", seeded)
            memory = MemoryLookup(
                self.memory,
                self.events,
                self.accounts,
                self.flags.get,
                MemoryConfig(top_k=settings.memory_top_k, count_k=settings.memory_count_k),
            )
            self.memory_writer = MemoryWriter(self.bus, self.memory, self.events, self.accounts)
            self.memory_lookup = memory

        factory = AccountFactory(rng)
        population = factory.generate(settings.population_size)
        await self.accounts.upsert_many(population)
        self.world = World(population, factory, rng)
        # One ID sequence for everyone, so IDs sort in the order things happened.
        ids = IdGenerator()
        console = self.console
        detection = None if console is None else console.detection_config()
        running, off = ([], set()) if console is None else console.rules.active()
        self.detection = DetectionWorker(
            self.bus,
            Detector(
                ids,
                config=detection,
                profiles=population,
                data_rules=running,
                switched_off=off,
            ),
            dry_runs=None if console is None else console.record_dry_runs,
        )
        # Everything the world does, kept for rule proposals and backtests. Lossless.
        self.collected_writer = (
            None if console is None else CollectedWriter(self.bus, console.collected)
        )
        tools = InvestigationTools(self.events, self.accounts, self.ticks, memory=memory)
        # Recorded runs consulted the committed seed memory, never the site's own, so their
        # replays consult it too and find the same past cases (`FrozenMemory`).
        recorded_tools = InvestigationTools(
            self.events,
            self.accounts,
            self.ticks,
            memory=MemoryLookup(
                frozen_seed(), self.events, self.accounts, self.flags.get, MemoryConfig()
            ),
        )
        validator = CaseValidator(self.events, self.accounts)
        limits = Limits(
            max_tool_calls=settings.agent_max_tool_calls, timeout_s=settings.agent_timeout_s
        )
        llm = self._llm or build_llm(settings)
        playbooks = None if console is None else console.playbooks
        rules = None if console is None else console.rules
        live = (
            None
            if llm is None
            else Investigator(llm, tools, validator, limits, playbooks=playbooks, rules=rules)
        )
        replay = None
        self.recorded_scenarios: dict[str, RecordedScenario] = {}
        if settings.replay_enabled:
            replay_llm = ReplayLLM.load(settings.recorded_investigations_dir)
            self.recorded_scenarios = load_recorded_scenarios(settings.recorded_scenarios_dir)
            if len(replay_llm) and self.recorded_scenarios:
                replay = Investigator(replay_llm, recorded_tools, validator, limits)
        self.agents = Agents(
            live,
            replay,
            self.budget,
            pause_s=settings.live_pause_after_refusal_s,
            spare_share=settings.spare_budget_share,
            visitors=self.visitor_keys,
            lend=lambda client: Investigator(
                client, tools, validator, limits, playbooks=playbooks, rules=rules
            ),
        )
        # Lossless on CASES, so built before the queue that publishes them.
        self.drafter: LessonDrafter | None = None
        if console is not None:
            agents = self.agents
            self.drafter = LessonDrafter(
                self.bus,
                console.drafts,
                self.events,
                self.accounts,
                lambda: console.take_draft_model(agents),
                titles=console.playbooks.titles,
            )
        self.investigations = InvestigationQueue(
            self.bus,
            self.cases,
            self.events,
            ids,
            self.agents,
            QueueConfig(concurrency=settings.agent_concurrency),
        )
        self.reviews = Reviews(self.investigations, self.events, self.actions)

        self.prices = PriceBook()
        self.feed = MarketFeed(
            self.prices,
            self.bus,
            live=settings.price_feed == "auto",
            deriv=DerivConfig(
                preferred_symbols=settings.symbols,
                stale_after_s=settings.feed_stale_after_s,
                backoff_base_s=settings.feed_backoff_base_s,
                backoff_cap_s=settings.feed_backoff_cap_s,
            ),
            connect=self._connect,
            fallback_specs=fallback_specs(settings.symbols),
            fallback_after_s=settings.feed_fallback_after_s,
            interval_s=settings.tick_interval_s,
            rng=random.Random(settings.seed),
        )

        traffic_config = TrafficConfig(
            min_eps=settings.traffic_min_eps, max_eps=settings.traffic_max_eps
        )
        self.traffic = BackgroundTraffic(
            self.world, self.prices, self.bus, ids, rng=rng, config=traffic_config
        )
        # Its own generator, so starting a scenario does not change what background traffic
        # does next.
        scenario_seed = None if settings.seed is None else f"{settings.seed}-scenarios"
        self.director = ScenarioDirector(
            self.world,
            self.prices,
            ids,
            rng=random.Random(scenario_seed),
            config=ScenarioConfig(
                random_per_hour=settings.scenario_random_per_hour,
                max_active=settings.scenario_max_active,
                start_level=settings.scenario_start_level,
                level_after=settings.scenario_level_after,
            ),
            payout_multiplier=traffic_config.payout_multiplier,
            bus=self.bus,
            ground_truth=self.ground_truth,
            recorded=self._recording_for,
        )

        self._consumers = [
            self._spawn(self.writer.run_events(), "event-store"),
            self._spawn(self.writer.run_accounts(), "account-store"),
            self._spawn(self.tick_writer.run(), "tick-store"),
            self._spawn(self.flag_writer.run(), "flag-store"),
            self._spawn(self.detection.run_events(), "detection"),
            self._spawn(self.detection.run_accounts(), "detection-accounts"),
            self._spawn(self.investigations.run(), "investigations"),
            self._spawn(self.metrics_worker.run(), "metrics"),
        ]
        if self.memory_writer is not None:
            self._consumers.append(self._spawn(self.memory_writer.run(), "memory"))
        if self.drafter is not None:
            self._consumers.append(self._spawn(self.drafter.run(), "lesson-drafts"))
        if self.collected_writer is not None:
            writer = self.collected_writer
            self._consumers += [
                self._spawn(writer.run_events(), "collected-events"),
                self._spawn(writer.run_accounts(), "collected-accounts"),
                self._spawn(writer.run_cases(), "collected-cases"),
            ]
            self._helpers.append(self._spawn(writer.run_flusher(), "collected-flush"))
        if self.console is not None:
            self._helpers.append(self._spawn(self._proposal_trigger(), "proposal-trigger"))
        if settings.simulator_enabled:
            self._producers = [
                self._spawn(self.feed.run(), "price-feed"),
                self._spawn(self.traffic.run(), "background-traffic"),
                self._spawn(self.director.run(), "scenarios"),
            ]

    async def stop(self) -> None:
        # Producers first, then let consumers finish what is already queued.
        for task in (*self._producers, *self._helpers):
            task.cancel()
        await asyncio.gather(*self._producers, *self._helpers, return_exceptions=True)
        await self.bus.close()
        if self._consumers:
            _, unfinished = await asyncio.wait(self._consumers, timeout=5)
            for task in unfinished:
                task.cancel()
            await asyncio.gather(*unfinished, return_exceptions=True)
        if self.collected_writer is not None:
            await self.collected_writer.flush()
        await self.db.dispose()
        if self.memory is not None:
            await self.memory.dispose()

    async def _proposal_trigger(self, every_s: float = 30.0) -> None:
        """Starts a round of rule proposals when the trigger the console chose is due."""
        console = self.console
        assert console is not None
        while True:
            await asyncio.sleep(every_s)
            try:
                totals = await console.collected.totals()
                schedule = await console.proposals.schedule(console.now(), totals)
                if schedule.due(console.now(), totals):
                    console.start_round(schedule.trigger, self)
            except Exception:
                logger.exception("could not check the rule proposal trigger")

    def _recording_for(self, code: str) -> RecordedScenario | None:
        """Replay mode: when the live model cannot investigate, scenarios are recordings."""
        if self.agents.replay is None or self.agents.live_ready():
            return None
        return self.recorded_scenarios.get(code)

    def status(self) -> WorldStatus:
        return WorldStatus(
            accounts=len(self.world.states),
            events_stored=self.writer.events_stored,
            events_per_second=self.writer.event_rate.rate(),
            ticks_stored=self.tick_writer.ticks_stored,
            price_source=self.feed.source,
            symbols=self.prices.symbols(),
            scenarios_running=len(self.director.active),
            scenario_level=self.director.level,
            scenario_levels=TOP_LEVEL,
            next_level_in=self.director.next_level_in,
            flags_open=len(self.detection.detector.open_flags),
            agent=self.investigations.agent_mode,
            model=self.investigations.model,
            agent_note=self.agents.why_not_live(),
            live_budget_left=self.budget.remaining() if self.agents.live is not None else None,
            visitor_keys_allowed=self.visitor_keys.enabled,
            visitor_key_providers=self.visitor_keys.providers,
            visitor_key_investigations=self.visitor_keys.investigations,
            visitor_keys=self.visitor_keys.count,
            on_visitor_key=self.agents.on_a_visitors_key(),
            cases=self.investigations.counts(),
        )

    @staticmethod
    def _spawn(work: Coroutine[Any, Any, None], name: str) -> asyncio.Task[None]:
        task = asyncio.create_task(work, name=name)
        task.add_done_callback(_report_crash)
        return task
