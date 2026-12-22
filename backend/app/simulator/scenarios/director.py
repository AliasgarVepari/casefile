"""Starts scenarios (on request, and now and then at random), runs their steps, and records
the ground truth."""

import asyncio
import contextlib
import dataclasses
import logging
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.bus.base import EventBus
from app.bus.topics import ACCOUNTS, EVENTS
from app.domain.clock import Clock, utcnow
from app.domain.events import Event
from app.domain.ids import IdGenerator
from app.market.prices import PriceBook
from app.simulator.actions import Actions
from app.simulator.ground_truth import GroundTruthStore, Origin, ScenarioRecord
from app.simulator.scenarios.levels import SCENARIOS, TOP_LEVEL, AnySpec
from app.simulator.scenarios.recorded import RecordedScenario, replay
from app.simulator.scenarios.script import ScenarioUnavailable, Script, UnknownScenario
from app.simulator.world import World

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ScenarioConfig:
    # Scenarios that start by themselves, on average, per hour. Fraud and look-alikes alike.
    random_per_hour: float = 4.0
    # More at once would crowd the screen and the investigation queue.
    max_active: int = 4
    # How often the director checks for due steps. Steps run at most this late.
    tick_s: float = 0.1
    # The run starts at this level and moves up after this many scenarios at the current one
    # (docs/design.md, section 5). 0: it never moves up.
    start_level: int = 1
    level_after: int = 20


@dataclass
class StepResult:
    events: list[Event] = field(default_factory=list)
    # Scenarios that started by themselves during this step.
    started: list[Script] = field(default_factory=list)
    finished: list[Script] = field(default_factory=list)


class ScenarioDirector:
    def __init__(
        self,
        world: World,
        prices: PriceBook,
        ids: IdGenerator,
        *,
        rng: random.Random,
        config: ScenarioConfig | None = None,
        clock: Clock = utcnow,
        payout_multiplier: float = 1.95,
        bus: EventBus | None = None,
        ground_truth: GroundTruthStore | None = None,
        recorded: Callable[[str], RecordedScenario | None] = lambda _code: None,
    ) -> None:
        """`recorded` says, when a scenario starts, whether to play a recording of it instead
        of generating a new run (replay mode, when no live investigation is possible)."""
        self.world = world
        self.config = config or ScenarioConfig()
        self.active: list[Script] = []
        self._actions = Actions(prices, ids, payout_multiplier=payout_multiplier)
        self._ids = ids
        self._rng = rng
        self._clock = clock
        self._bus = bus
        self._ground_truth = ground_truth
        self._next_random: datetime | None = None
        self._recorded = recorded
        self.level = min(max(self.config.start_level, 1), TOP_LEVEL)
        self._at_level = 0

    def reconfigure(self, **changes: float) -> None:
        """A console setting changed while the world runs."""
        self.config = dataclasses.replace(self.config, **changes)  # type: ignore[arg-type]
        if "random_per_hour" in changes:
            self._next_random = None

    @property
    def next_level_in(self) -> int | None:
        """Scenarios still to start before the next level, or None at the top or when fixed."""
        if self.level >= TOP_LEVEL or self.config.level_after <= 0:
            return None
        return self.config.level_after - self._at_level

    def start(self, code: str, now: datetime, origin: Origin = "injected") -> Script:
        spec = SCENARIOS.get(code)
        if spec is None:
            raise UnknownScenario(code)
        if spec.level > self.level:
            raise ScenarioUnavailable(
                f"{code} unlocks at level {spec.level}; this run is at level {self.level}"
            )
        return self.start_spec(spec, now, origin)

    def start_spec(self, spec: AnySpec, now: datetime, origin: Origin = "injected") -> Script:
        """Start a scenario from its description, whatever the level (tests use this)."""
        code = spec.code
        if len(self.active) >= self.config.max_active:
            raise ScenarioUnavailable("too many scenarios are already running")
        recording = self._recorded(code)
        # A recording carries its own quotes, so it does not wait for prices.
        if recording is None and spec.needs_prices and not self._actions.prices.symbols():
            raise ScenarioUnavailable("waiting for the first prices")
        script = Script(
            spec,
            self._ids.new("scn"),
            now,
            world=self.world,
            actions=self._actions,
            rng=self._rng,
            origin=origin,
        )
        if recording is not None:
            replay(script, recording, self._ids)
            script.recording = recording
        else:
            spec.build(script)  # may raise ScenarioUnavailable; nothing is reserved until then
        self.world.reserve(script.account_ids)
        self.active.append(script)
        self._count_toward_level()
        return script

    def _count_toward_level(self) -> None:
        if self.next_level_in is None:
            return
        self._at_level += 1
        if self._at_level >= self.config.level_after:
            self.level += 1
            self._at_level = 0
            logger.info("scenarios move up to level %d", self.level)

    def step(self, now: datetime) -> StepResult:
        result = StepResult()
        result.started = self._random_arrivals(now)
        for script in self.active:
            result.events += script.run_due(now)
        result.finished = [script for script in self.active if script.finished]
        for script in result.finished:
            self.active.remove(script)
            self.world.release(script.account_ids)
        return result

    def _random_arrivals(self, now: datetime) -> list[Script]:
        rate = self.config.random_per_hour
        if rate <= 0:
            return []
        if self._next_random is None:
            self._next_random = now + self._gap(rate)
        started: list[Script] = []
        while self._next_random <= now:
            self._next_random += self._gap(rate)
            # Busy, or no prices yet: then this one simply does not happen.
            with contextlib.suppress(ScenarioUnavailable):
                started.append(self.start(self._rng.choice(self.offered()), now, "random"))
        return started

    def offered(self) -> list[str]:
        """The codes the random mix picks from: the current level and below, in a fixed order."""
        return [code for code, spec in SCENARIOS.items() if spec.level <= self.level]

    def _gap(self, per_hour: float) -> timedelta:
        return timedelta(seconds=self._rng.expovariate(per_hour / 3600))

    # --- running inside the app ---

    async def inject(self, code: str) -> Script:
        script = self.start(code, self._clock())
        await self._save(script.record())
        return script

    async def run(self) -> None:
        assert self._bus is not None, "a running director needs a bus"
        while True:
            await asyncio.sleep(self.config.tick_s)
            now = self._clock()
            result = self.step(now)
            # Drained with no await since the step, so a new account is announced before
            # anything else can publish an event for it.
            for account in self.world.drain_new_accounts():
                await self._bus.publish(ACCOUNTS, account)
            for event in result.events:
                await self._bus.publish(EVENTS, event)
            for script in result.started:
                await self._save(script.record())
            for script in result.finished:
                await self._save(script.record(finished_at=now))

    async def _save(self, record: ScenarioRecord) -> None:
        if self._ground_truth is None:
            return
        try:
            await self._ground_truth.save(record)
        except Exception:
            logger.exception("could not record ground truth for %s", record.run_id)
