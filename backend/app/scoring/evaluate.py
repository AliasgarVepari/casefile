"""Offline evaluation (`make eval`): the scorecard from a fixed seed (brief, section 9).

Plays every scenario (six times each by default, in a seeded order) into ordinary background
traffic on a simulated clock, with simulated prices. The real rules watch every event. After
each scenario, every open flag is investigated, low ones included (in the app low flags wait
for a visitor; here they are the only way to score the look-alikes). Then the same `score`
as the live panel compares it all with the ground truth.

The investigator is the no-model baseline unless the real model is asked for (`--agent live`,
which costs money on the paid tier: about three requests per case). The simulated clock stands
still while an investigation runs, so the latency is the flag's delay in simulated time plus
the investigation's real duration.

`EVAL_SEED` is used only here. Thresholds are never tuned against it.
"""

import argparse
import asyncio
import random
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from app.agent.llm.base import LLMClient
from app.agent.loop import Investigator, Limits
from app.agent.tools import InvestigationTools
from app.agent.validator import CaseValidator
from app.bus import InMemoryBus
from app.detection import Detector
from app.domain.accounts import Account
from app.domain.cases import CaseFile
from app.domain.events import Event
from app.domain.flags import Flag
from app.domain.ids import IdGenerator
from app.domain.market import Tick
from app.market import PriceBook, fallback_specs
from app.market.fallback import RandomWalkFeed
from app.scoring.baseline import RuleBaseline
from app.scoring.scorecard import WITH_REPORT, Pricing, Rate, Scorecard, score
from app.simulator import AccountFactory, BackgroundTraffic, World
from app.simulator.ground_truth import ScenarioRecord
from app.simulator.scenarios import ScenarioConfig, ScenarioDirector
from app.simulator.scenarios.catalogue import CATALOGUE
from app.simulator.scenarios.recorded import RecordedScenario
from app.store import AccountStore, Database, EventStore, TickStore

EVAL_SEED = 41_017
# With the real model, cases run one after another and wait their turn under the per-minute cap
# (the app refuses after 15 s instead, so a visitor is not kept waiting).
LIVE_MAX_WAIT_S = 60.0
START = datetime(2026, 6, 1, 9, 0, tzinfo=UTC)
AgentChoice = Literal["baseline", "live"]


@dataclass(frozen=True)
class EvalConfig:
    seed: int = EVAL_SEED
    runs_per_scenario: int = 6
    # Ordinary traffic before the first scenario, and between scenarios.
    warm_up_s: float = 120.0
    gap_s: float = 45.0
    # After a scenario's last step, for flags still on their way.
    tail_s: float = 5.0
    dt: float = 0.1
    population: int = 200
    symbols: tuple[str, ...] = ("R_50", "R_75", "R_100")


@dataclass
class EvalResult:
    config: EvalConfig
    agent: str
    scorecard: Scorecard
    events: int
    flags_by_severity: dict[str, int] = field(default_factory=dict)
    # Every investigated case by status, and the first error of each case that has one.
    outcomes: dict[str, int] = field(default_factory=dict)
    errors: dict[str, int] = field(default_factory=dict)
    # Model turns answered (a refused request leaves none).
    model_requests: int = 0
    simulated_s: float = 0.0
    wall_s: float = 0.0


class _Clock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def schedule(config: EvalConfig) -> list[str]:
    """Every scenario `runs_per_scenario` times, in an order fixed by the seed."""
    codes = [code for code in CATALOGUE for _ in range(config.runs_per_scenario)]
    random.Random(f"{config.seed}-schedule").shuffle(codes)
    return codes


class _World:
    """The simulator, prices and detection, stepped by hand on a simulated clock. Without
    `background`, only scenarios produce events (recording uses that)."""

    def __init__(
        self,
        config: EvalConfig,
        *,
        start: datetime = START,
        background: bool = True,
        recorded: Callable[[str], RecordedScenario | None] = lambda _code: None,
    ) -> None:
        self.config = config
        self.background = background
        self.clock = _Clock(start)
        seed = config.seed
        rng = random.Random(seed)
        self.ids = IdGenerator(self.clock, random.Random(seed))
        self.prices = PriceBook()
        self.feed = RandomWalkFeed(
            fallback_specs(list(config.symbols)),
            self.prices,
            InMemoryBus(),
            clock=self.clock,
            rng=random.Random(f"{seed}-prices"),
        )
        factory = AccountFactory(rng, self.clock)
        self.population = factory.generate(config.population)
        self.world = World(self.population, factory, rng)
        self.traffic = BackgroundTraffic(
            self.world, self.prices, InMemoryBus(), self.ids, clock=self.clock, rng=rng
        )
        self.director = ScenarioDirector(
            self.world,
            self.prices,
            self.ids,
            rng=random.Random(f"{seed}-scenarios"),
            config=ScenarioConfig(random_per_hour=0, max_active=len(CATALOGUE)),
            clock=self.clock,
            recorded=recorded,
        )
        self.detector = Detector(self.ids, clock=self.clock, profiles=self.population)
        self.flags: dict[str, Flag] = {}
        self.new_events: list[Event] = []
        self.new_ticks: list[Tick] = []
        self.new_accounts: list[Account] = list(self.population)
        self.events_seen = 0
        self._steps = 0
        # Background traffic keeps the app's pace: a pause of 1/max to 1/min eps between events.
        self._next_background = self.clock() + timedelta(seconds=self.traffic.next_delay())
        self._steps_per_tick = max(1, round(1 / config.dt))
        self._move_prices()

    def _move_prices(self) -> None:
        for symbol in self.config.symbols:
            tick = self.feed.next_tick(symbol)
            self.prices.update(tick)
            self.new_ticks.append(tick)

    def advance(self) -> None:
        self.clock.advance(self.config.dt)
        self._steps += 1
        if self._steps % self._steps_per_tick == 0:
            self._move_prices()
        now = self.clock()
        events = self.director.step(now).events
        if self.background and now >= self._next_background:
            self._next_background = now + timedelta(seconds=self.traffic.next_delay())
            background = self.traffic.step(now)
            if background is not None:
                events.append(background)
        accounts = self.world.drain_new_accounts()
        self.detector.know(accounts)
        self.new_accounts += accounts
        for event in sorted(events, key=lambda e: e.event_id):
            for flag in self.detector.process(event):
                self.flags[flag.flag_id] = flag
        self.new_events += events
        self.events_seen += len(events)

    def run_for(self, seconds: float) -> None:
        for _ in range(round(seconds / self.config.dt)):
            self.advance()

    def play(self, code: str) -> tuple[ScenarioRecord, datetime]:
        """Run one scenario to its end. Returns its record and the time of its last event."""
        script = self.director.start(code, self.clock())
        for _ in range(round(300 / self.config.dt)):
            if script.finished:
                break
            self.advance()
        if not script.finished:
            raise RuntimeError(f"{code} did not finish within five simulated minutes")
        record = script.record(finished_at=self.clock())
        last = max(event.occurred_at for event in script.events)
        self.run_for(self.config.tail_s)
        return record, last


async def evaluate(
    config: EvalConfig | None = None,
    llm: LLMClient | None = None,
    *,
    pricing: Pricing | None = None,
    limits: Limits | None = None,
    progress: bool = False,
) -> EvalResult:
    config = config or EvalConfig()
    llm = llm or RuleBaseline()
    started = time.perf_counter()
    sim = _World(config)
    runs: list[ScenarioRecord] = []
    last_event_at: dict[str, datetime] = {}
    cases: list[CaseFile] = []
    investigated: set[str] = set()

    with tempfile.TemporaryDirectory(prefix="casefile-eval-") as folder:
        db = Database(Path(folder) / "eval.db")
        await db.create_schema(fresh=True)
        events, accounts, ticks = EventStore(db), AccountStore(db), TickStore(db)
        investigator = Investigator(
            llm,
            InvestigationTools(events, accounts, ticks),
            CaseValidator(events, accounts),
            limits,
        )

        async def checkpoint() -> None:
            """Store what happened so far, then investigate every flag still open."""
            await accounts.upsert_many(sim.new_accounts)
            await events.append(sim.new_events)
            await ticks.append(sim.new_ticks)
            sim.new_accounts, sim.new_events, sim.new_ticks = [], [], []
            waiting = [
                flag
                for flag_id, flag in sorted(sim.flags.items())
                if flag.status == "open" and flag_id not in investigated
            ]
            for flag in waiting:
                investigated.add(flag.flag_id)
                began = time.perf_counter()
                outcome = await investigator.investigate(flag)
                took = timedelta(seconds=time.perf_counter() - began)
                cases.append(
                    CaseFile(
                        case_id=sim.ids.new("case"),
                        flag=flag,
                        status=outcome.status,
                        created_at=flag.created_at,
                        updated_at=flag.created_at + took,
                        mode=llm.mode,
                        model=llm.model,
                        report=outcome.report,
                        errors=outcome.errors,
                        trace=outcome.trace,
                        finished_at=flag.created_at + took,
                    )
                )

        try:
            sim.run_for(config.warm_up_s)
            codes = schedule(config)
            for number, code in enumerate(codes, 1):
                record, last = sim.play(code)
                runs.append(record)
                last_event_at[record.run_id] = last
                await checkpoint()
                if progress:
                    print(f"  {number}/{len(codes)} {code}", file=sys.stderr, flush=True)
                sim.run_for(config.gap_s)
            await checkpoint()
        finally:
            await db.dispose()

    flags = list(sim.flags.values())
    severities: dict[str, int] = {}
    for flag in flags:
        if flag.status != "superseded":
            severities[flag.severity.value] = severities.get(flag.severity.value, 0) + 1
    outcomes = Counter(case.status for case in cases)
    errors = Counter(case.errors[0][:200] for case in cases if case.errors)
    return EvalResult(
        config=config,
        agent=llm.model,
        scorecard=score(
            runs=runs,
            flags=flags,
            cases=cases,
            last_event_at=last_event_at,
            pricing=pricing or Pricing(),
        ),
        events=sim.events_seen,
        flags_by_severity=severities,
        outcomes=dict(outcomes),
        errors=dict(errors),
        model_requests=sum(1 for case in cases for entry in case.trace if entry.kind == "model"),
        simulated_s=(sim.clock() - START).total_seconds(),
        wall_s=time.perf_counter() - started,
    )


def _percent(rate: Rate) -> str:
    return "n/a" if rate.value is None else f"{rate.value:.0%}"


def table(result: EvalResult) -> str:
    """The scorecard as a Markdown table, ready for the README."""
    card = result.scorecard
    config = result.config
    runs = card.fraud_runs + card.look_alike_runs
    if result.agent == RuleBaseline.model:
        agent = f"{result.agent} (no model: each case file restates the rule that fired)"
    else:
        agent = f"{result.agent} (live model)"
    seconds = card.median_seconds_to_case_file
    tokens = card.avg_tokens_per_case
    cost = card.avg_cost_per_case_usd
    if cost is None:
        cost_text = "n/a"
    elif result.agent == RuleBaseline.model:
        cost_text = "$0 (no model)"
    elif card.priced:
        cost_text = f"${cost:.4f}"
    else:
        cost_text = "$0 (free tier)"
    severities = ", ".join(f"{n} {s}" for s, n in sorted(result.flags_by_severity.items()))
    rows = [
        ("Rule recall", _percent(card.rule_recall), f"{card.rule_recall.total} fraud runs"),
        ("Rule precision", _percent(card.rule_precision), f"{card.rule_precision.total} flags"),
        (
            "Rule precision, high flags",
            _percent(card.high_flag_precision),
            f"{card.high_flag_precision.total} high flags",
        ),
        (
            "Typology accuracy",
            _percent(card.typology_accuracy),
            f"{card.typology_accuracy.total} case files on fraud runs",
        ),
        (
            "False-alarm rate on look-alikes",
            _percent(card.false_alarm_rate),
            f"{card.false_alarm_rate.total} case files on look-alikes",
        ),
        (
            "First-pass validation",
            _percent(card.first_pass_valid),
            f"{card.first_pass_valid.total} case files submitted",
        ),
        (
            "Median seconds, last scenario event to case file",
            "n/a" if seconds is None else f"{seconds:.1f}",
            f"{card.timed_cases} case files on fraud runs",
        ),
        (
            "Tokens per case",
            "n/a" if tokens is None else f"{tokens:,.0f}",
            f"{card.investigations} investigations",
        ),
        ("Cost per case", cost_text, ""),
    ]
    cases = sum(result.outcomes.values())
    ended = ", ".join(
        f"{n} {status.replace('_', ' ')}" for status, n in sorted(result.outcomes.items())
    )
    reported = sum(n for status, n in result.outcomes.items() if status in WITH_REPORT)
    outcome_line = f"Case outcomes: {ended or 'none'}."
    if result.agent != RuleBaseline.model:
        outcome_line += f" Model requests answered: {result.model_requests}."
    if reported < cases:
        outcome_line += (
            f" {cases - reported} of {cases} cases ended without a case file, so the agent "
            "measures below cover only the rest."
        )
    lines = [
        f"Casefile evaluation: seed {config.seed}, {runs} scenarios "
        f"({card.fraud_runs} fraud, {card.look_alike_runs} look-alikes), simulated prices, "
        f"{result.events:,} events, flags: {severities or 'none'}.",
        f"Agent: {agent}.",
        outcome_line,
        "",
        "| Metric | Result | Out of |",
        "|---|---|---|",
        *(f"| {name} | {value} | {basis} |" for name, value, basis in rows),
        "",
        "Every flag is investigated here, low ones included; in the app low flags wait for a "
        "visitor. Latency is the flag's delay in simulated time plus the investigation's real "
        "duration.",
    ]
    return "\n".join(lines)


async def _main(agent: AgentChoice, config: EvalConfig) -> int:
    # Imported here: settings read .env, and only this command needs them.
    from app.config import get_settings
    from app.runtime import build_llm

    settings = get_settings()
    llm: LLMClient | None = None
    if agent == "live":
        llm = build_llm(settings, max_wait_s=LIVE_MAX_WAIT_S)
        if llm is None:
            print("make eval AGENT=live needs GEMINI_API_KEY in .env", file=sys.stderr)
            return 2
    pricing = Pricing(
        input_usd_per_million=settings.llm_usd_per_million_input_tokens,
        output_usd_per_million=settings.llm_usd_per_million_output_tokens,
    )
    limits = Limits(
        max_tool_calls=settings.agent_max_tool_calls, timeout_s=settings.agent_timeout_s
    )
    result = await evaluate(config, llm, pricing=pricing, limits=limits, progress=agent == "live")
    print(table(result))
    for error, count in sorted(result.errors.items(), key=lambda item: -item[1]):
        print(f"  {count} x {error}", file=sys.stderr)
    print(
        f"\n({result.simulated_s / 60:.0f} simulated minutes in {result.wall_s:.0f} s)",
        file=sys.stderr,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="make eval", description=__doc__.splitlines()[0])
    parser.add_argument("--agent", choices=["baseline", "live"], default="baseline")
    parser.add_argument("--seed", type=int, default=EVAL_SEED)
    parser.add_argument("--runs-per-scenario", type=int, default=6)
    options = parser.parse_args(argv)
    config = EvalConfig(seed=options.seed, runs_per_scenario=options.runs_per_scenario)
    return asyncio.run(_main(options.agent, config))


if __name__ == "__main__":
    sys.exit(main())
