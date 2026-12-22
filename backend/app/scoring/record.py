"""Records the live model investigating each scenario, for replay mode (`make record`).

Owner's decision (12 Dec 2026): replay mode plays a recorded scenario again exactly and replays
the investigation recorded with it. This makes those recordings. Each scenario is played on its
own, with no background traffic, so its accounts hold only what the scenario did. Every flag is
investigated the moment it is raised, as the app does, while the simulated clock waits.

A recording is kept only if every investigation ended with a case file that passed the
validator first time, named the right typology for fraud, and, for a look-alike, recommended
nothing stronger than `monitor` (acceptance criterion 3). Levels 1 and 2 are recorded; level 3
raises no flag. Every investigation consults the committed seed memory, as replays will.
A recording is then replayed offline before it is written, so one that cannot be replayed
never reaches the app. Each scenario gets two attempts.

It spends money: about thirty live investigations, a few dollars at most. Ask the owner
first.

The two halves are written apart: the scenario to `app/simulator/scenarios/recorded/<code>.json`
and each investigation to `app/agent/recordings/`, named by the flag's rule and severity, so the
agent never learns which scenario it is looking at.
"""

import argparse
import asyncio
import hashlib
import sys
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.agent.llm.base import Item, LLMClient, LLMError, ModelTurn, NotRecorded, ToolSpec
from app.agent.llm.replay import DIRECTORY as AGENT_DIRECTORY
from app.agent.llm.replay import RecordedInvestigation, ReplayLLM
from app.agent.loop import Investigator, Limits, Outcome
from app.agent.tools import InvestigationTools
from app.agent.validator import CaseValidator
from app.domain.flags import Flag
from app.learning.memory import FrozenMemory, MemoryLookup
from app.learning.seed import frozen_seed
from app.learning.similarity import MemoryConfig
from app.scoring.evaluate import START, EvalConfig, _World
from app.scoring.scorecard import STRONGER_THAN_MONITOR
from app.simulator.scenarios.levels import SCENARIOS
from app.simulator.scenarios.recorded import DIRECTORY as SCENARIO_DIRECTORY
from app.simulator.scenarios.recorded import RecordedScenario
from app.simulator.scenarios.script import Script
from app.store import AccountStore, Database, EventStore, TickStore

# Not the evaluation's seed: recordings must not be tuned against the evaluation.
RECORD_SEED = 77_003
# Long enough for the first prices to arrive before a scenario starts.
WARM_UP_S = 3.0
# A replay is checked in another place and time, so nothing can match by accident.
REPLAY_START = START + timedelta(days=3, hours=7, minutes=13, seconds=17)
# Levels 1 and 2. Level 3 raises no flag, so there is no investigation to record.
RECORDABLE = [code for code, spec in SCENARIOS.items() if spec.level <= 2]


@dataclass
class Investigated:
    flag: Flag
    outcome: Outcome
    conversation: list[Item]


@dataclass
class Played:
    script: Script
    existing: set[str]
    investigations: list[Investigated]


class _Capture:
    """Keeps the whole conversation of the investigation in progress."""

    def __init__(self, inner: LLMClient) -> None:
        self.inner = inner
        self.model = inner.model
        self.mode = inner.mode
        self._conversation: list[Item] = []

    async def next_turn(self, system: str, history: list[Item], tools: list[ToolSpec]) -> ModelTurn:
        turn = await self.inner.next_turn(system, history, tools)
        self._conversation = [*history, turn]
        return turn

    def take(self) -> list[Item]:
        taken, self._conversation = self._conversation, []
        return taken


class Spend:
    """Counts what the model costs and refuses further requests once the cap is reached.

    The check comes before each request, so a run can pass the cap by at most the requests
    already in flight (one per investigation running at once, about $0.03 each)."""

    def __init__(self, inner: LLMClient, *, usd_in: float, usd_out: float, cap_usd: float) -> None:
        self.inner = inner
        self.model = inner.model
        self.mode = inner.mode
        self.usd = 0.0
        self.cap_usd = cap_usd
        self._usd_in = usd_in / 1_000_000
        self._usd_out = usd_out / 1_000_000

    @property
    def exhausted(self) -> bool:
        return self.usd >= self.cap_usd

    async def next_turn(self, system: str, history: list[Item], tools: list[ToolSpec]) -> ModelTurn:
        if self.exhausted:
            raise LLMError(f"the spending cap of ${self.cap_usd:.2f} for this recording is reached")
        turn = await self.inner.next_turn(system, history, tools)
        self.usd += (turn.input_tokens or 0) * self._usd_in + (
            turn.output_tokens or 0
        ) * self._usd_out
        return turn


async def play(
    code: str,
    llm: LLMClient,
    *,
    seed: int = RECORD_SEED,
    start: datetime = START,
    recording: RecordedScenario | None = None,
    limits: Limits | None = None,
    memory: FrozenMemory | None = None,
) -> Played:
    """One scenario on its own (or a recording of it), every flag investigated when raised.
    The investigator consults `memory` (by default the committed seed) as the live one must."""
    config = EvalConfig(seed=seed, population=60)
    sim = _World(
        config,
        start=start,
        background=False,
        recorded=lambda wanted: recording if wanted == code else None,
    )
    capture = _Capture(llm)
    investigations: list[Investigated] = []
    with tempfile.TemporaryDirectory(prefix="casefile-record-") as folder:
        db = Database(Path(folder) / "record.db")
        await db.create_schema(fresh=True)
        events, accounts, ticks = EventStore(db), AccountStore(db), TickStore(db)
        lookup = MemoryLookup(
            memory if memory is not None else frozen_seed(),
            events,
            accounts,
            _no_other_flag,
            MemoryConfig(),
        )
        investigator = Investigator(
            capture,
            InvestigationTools(events, accounts, ticks, memory=lookup),
            CaseValidator(events, accounts),
            limits,
        )

        async def flush() -> None:
            await accounts.upsert_many(sim.new_accounts)
            await events.append(sim.new_events)
            await ticks.append(sim.new_ticks)
            sim.new_accounts, sim.new_events, sim.new_ticks = [], [], []

        try:
            sim.run_for(WARM_UP_S)
            existing = set(sim.world.states)
            script = sim.director.start_spec(SCENARIOS[code], sim.clock())
            seen = set(sim.flags)
            tail = round(config.tail_s / config.dt)
            for _ in range(round(300 / config.dt)):
                if script.finished:
                    if tail == 0:
                        break
                    tail -= 1
                sim.advance()
                new = [flag for flag_id, flag in sim.flags.items() if flag_id not in seen]
                if new:
                    await flush()
                for flag in new:
                    seen.add(flag.flag_id)
                    try:
                        outcome = await investigator.investigate(flag)
                    except NotRecorded as error:
                        outcome = Outcome("needs_manual", errors=[f"not recorded: {error}"])
                    investigations.append(Investigated(flag, outcome, capture.take()))
            else:
                raise RuntimeError(f"{code} did not finish within five simulated minutes")
            await flush()
        finally:
            await db.dispose()
    return Played(script, existing, investigations)


async def _no_other_flag(_flag_id: str) -> Flag | None:
    return None  # the memory tool is only ever asked about the flag under investigation


async def flagged_seed(code: str, seed: int, *, tries: int = 30) -> int:
    """The first seed from `seed` on at which the scenario raises a flag. Looking costs
    nothing: an investigator that is never called. Some look-alikes are not always flagged."""

    class _Never:
        model = "none"
        mode = "scripted"

        async def next_turn(self, *_: object) -> ModelTurn:
            raise NotRecorded("only looking for flags")

    for candidate in range(seed, seed + tries):
        if (await play(code, _Never(), seed=candidate)).investigations:  # type: ignore[arg-type]
            return candidate
    raise RuntimeError(f"{code} raised no flag in {tries} seeds from {seed}")


def problems(played: Played) -> list[str]:
    """Why this run cannot be a recording; empty if it can."""
    spec = played.script.spec
    found: list[str] = []
    if not played.investigations:
        found.append("no flag was raised")
    for done in played.investigations:
        name = f"{done.flag.rule_id} {done.flag.severity.value}"
        outcome = done.outcome
        if outcome.status != "awaiting_review" or outcome.report is None:
            found.append(f"{name}: {outcome.status} {'; '.join(outcome.errors)}".strip())
            continue
        checks = [entry for entry in outcome.trace if entry.kind == "validation"]
        if checks and checks[0].error is not None:
            found.append(f"{name}: the first case file was rejected")
        action = outcome.report.recommended_action
        if not spec.fraud and action in STRONGER_THAN_MONITOR:
            found.append(f"{name}: recommended {action} on a look-alike")
        typology = outcome.report.typology
        if spec.fraud and typology != spec.typology:
            found.append(f"{name}: named {typology}, the answer is {spec.typology}")
    return found


def _file_name(recording: RecordedInvestigation) -> str:
    digest = hashlib.sha1(recording.key.encode()).hexdigest()[:10]
    rule = recording.flag["rule"].split()[0]
    return f"{rule}-{recording.flag['severity']}-{digest}.json"


async def record(
    code: str,
    llm: LLMClient,
    *,
    seed: int,
    attempts: int = 2,
    limits: Limits | None = None,
    scenario_directory: Path = SCENARIO_DIRECTORY,
    agent_directory: Path = AGENT_DIRECTORY,
    log: "Log | None" = None,
) -> list[str]:
    """Record one scenario and write it. Returns the problems if no attempt could be kept."""
    say = log or Log(quiet=True)
    found: list[str] = []
    for attempt in range(attempts):
        chosen = await flagged_seed(code, seed + 1000 * attempt)
        played = await play(code, llm, seed=chosen, limits=limits)
        found = problems(played)
        if found:
            say(f"  {code} attempt {attempt + 1}: {'; '.join(found)}")
            continue
        now = datetime.now(UTC)
        investigations = [
            RecordedInvestigation.from_conversation(
                done.conversation, model=llm.model, recorded_at=now
            )
            for done in played.investigations
        ]
        scenario = RecordedScenario.capture(
            played.script, existing=played.existing, model=llm.model, recorded_at=now
        ).model_copy(update={"investigations": [_file_name(i) for i in investigations]})
        replayed = await play(
            code, ReplayLLM(investigations), seed=chosen + 1, start=REPLAY_START, recording=scenario
        )
        found = [f"replay: {problem}" for problem in problems(replayed)]
        if len(replayed.investigations) != len(investigations):
            found.append(
                f"replay: {len(replayed.investigations)} flags, recorded {len(investigations)}"
            )
        if found:
            say(f"  {code} attempt {attempt + 1}: {'; '.join(found)}")
            continue
        _write(scenario, investigations, scenario_directory, agent_directory)
        tokens = sum(
            (entry.input_tokens or 0) + (entry.output_tokens or 0)
            for done in played.investigations
            for entry in done.outcome.trace
            if entry.kind == "model"
        )
        say(f"  {code}: {len(investigations)} investigations recorded, {tokens:,} tokens")
        return []
    return found


def _write(
    scenario: RecordedScenario,
    investigations: list[RecordedInvestigation],
    scenario_directory: Path,
    agent_directory: Path,
) -> None:
    scenario_directory.mkdir(parents=True, exist_ok=True)
    agent_directory.mkdir(parents=True, exist_ok=True)
    old = scenario_directory / f"{scenario.code}.json"
    if old.is_file():
        for name in RecordedScenario.model_validate_json(old.read_text()).investigations:
            (agent_directory / name).unlink(missing_ok=True)
    old.write_text(scenario.model_dump_json(indent=1) + "\n")
    for recording in investigations:
        path = agent_directory / _file_name(recording)
        path.write_text(recording.model_dump_json(indent=1) + "\n")


class Log:
    def __init__(self, *, quiet: bool = False) -> None:
        self.quiet = quiet

    def __call__(self, line: str) -> None:
        if not self.quiet:
            print(line, file=sys.stderr, flush=True)


async def _main(codes: list[str], cap_usd: float) -> int:
    from app.config import get_settings
    from app.runtime import build_llm
    from app.scoring.evaluate import LIVE_MAX_WAIT_S

    settings = get_settings()
    live = build_llm(settings, max_wait_s=LIVE_MAX_WAIT_S)
    if live is None:
        print("make record needs GEMINI_API_KEY in .env", file=sys.stderr)
        return 2
    llm = Spend(
        live,
        usd_in=settings.llm_usd_per_million_input_tokens,
        usd_out=settings.llm_usd_per_million_output_tokens,
        cap_usd=cap_usd,
    )
    limits = Limits(
        max_tool_calls=settings.agent_max_tool_calls, timeout_s=settings.agent_timeout_s
    )
    failed: dict[str, list[str]] = {}
    for index, code in enumerate(codes):
        if llm.exhausted:
            failed[code] = [f"not tried: the spending cap of ${cap_usd:.2f} is reached"]
            continue
        found = await record(code, llm, seed=RECORD_SEED + index, limits=limits, log=Log())
        if found:
            failed[code] = found
        print(f"  spent so far: ${llm.usd:.2f} of ${cap_usd:.2f}", file=sys.stderr, flush=True)
    for code, found in failed.items():
        print(f"{code} not recorded: {'; '.join(found)}", file=sys.stderr)
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="make record", description=__doc__.splitlines()[0])
    parser.add_argument(
        "codes", nargs="*", default=RECORDABLE, help="default: levels 1 and 2 (F, D and H)"
    )
    parser.add_argument(
        "--max-usd",
        type=float,
        default=1.85,
        help="stop asking the model once this much is spent (default 1.85; owner approved $2)",
    )
    options = parser.parse_args(argv)
    unknown = [code for code in options.codes if code not in RECORDABLE]
    if unknown:
        parser.error(f"unknown scenario {', '.join(unknown)}")
    return asyncio.run(_main(options.codes, options.max_usd))


if __name__ == "__main__":
    sys.exit(main())
