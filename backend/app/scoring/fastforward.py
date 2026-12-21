"""Fast-forward (`make fastforward`, docs/design.md, section 4): weeks of scenarios in minutes.

A world on a simulated clock plays the scenarios at the app's own pace (four an hour by
default) among ordinary traffic. Every flag is investigated by an investigator with a memory,
and the simulated reviewer gives each case a verdict and a reason. Later cases find earlier
ones in memory. At the end the memory is written to the seed file that an empty memory loads
at startup.

Only the stretch around each scenario is simulated step by step (warm-up traffic, the scenario,
its tail and a gap of ordinary traffic); the quiet time until the next one is skipped, so a week
takes about a minute with the no-model baseline.

The investigator is the no-model baseline unless the real model is asked for (`--agent live`:
the site's Gemini model, which costs money; it stops at `--max-usd`).
"""

import argparse
import asyncio
import random
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from app.agent.llm.base import LLMClient
from app.agent.loop import Investigator, Limits
from app.agent.tools import MEMORY_TOOL, InvestigationTools
from app.agent.validator import CaseValidator
from app.domain.cases import CaseFile
from app.domain.flags import Flag
from app.learning.features import flag_features
from app.learning.memory import MemoryLookup, MemoryStore
from app.learning.seed import export_seed
from app.learning.similarity import MemoryConfig
from app.learning.writer import record_of
from app.scoring.baseline import RuleBaseline
from app.scoring.evaluate import EvalConfig, _World
from app.scoring.reviewer import SimulatedReviewer
from app.scoring.scorecard import GRACE, WITH_REPORT, Pricing
from app.simulator.ground_truth import ScenarioRecord
from app.simulator.scenarios.catalogue import CATALOGUE
from app.store import AccountStore, Database, EventStore, TickStore

FAST_FORWARD_SEED = 52_331
LIVE_MAX_WAIT_S = 60.0


@dataclass(frozen=True)
class FastForwardConfig:
    seed: int = FAST_FORWARD_SEED
    days: float = 7.0
    # The app's own rate of scenarios that start by themselves.
    scenarios_per_hour: float = 4.0
    # Ordinary traffic simulated before the first scenario and after each one.
    warm_up_s: float = 120.0
    gap_s: float = 45.0
    # Share of the simulated reviewer's verdicts that are wrong on purpose.
    error_rate: float = 0.0

    @property
    def scenarios(self) -> int:
        return round(self.days * 24 * self.scenarios_per_hour)


@dataclass
class FastForwardResult:
    scenarios: int = 0
    investigated: int = 0
    remembered: int = 0
    approved: int = 0
    rejected: int = 0
    # Investigations whose memory lookup found at least one past case.
    lookups_with_precedents: int = 0
    cost_usd: float = 0.0
    stopped_early: str | None = None
    simulated_s: float = 0.0
    wall_s: float = 0.0


def belongs_to(flag: Flag, runs: list[ScenarioRecord]) -> ScenarioRecord | None:
    """The scenario run a flag belongs to (the scorecard's definition), or None."""
    for run in reversed(runs):
        end = run.finished_at or flag.created_at
        if set(flag.account_ids) & set(run.account_ids) and (
            run.started_at <= flag.created_at <= end + GRACE
        ):
            return run
    return None


async def fast_forward(
    config: FastForwardConfig,
    memory: MemoryStore,
    llm: LLMClient | None = None,
    *,
    pricing: Pricing | None = None,
    limits: Limits | None = None,
    max_usd: float | None = None,
    progress: bool = False,
) -> FastForwardResult:
    llm = llm or RuleBaseline()
    pricing = pricing or Pricing()
    started = time.perf_counter()
    result = FastForwardResult()
    sim = _World(EvalConfig(seed=config.seed, warm_up_s=config.warm_up_s, gap_s=config.gap_s))
    start = sim.clock()
    rng = random.Random(f"{config.seed}-fast-forward")
    reviewer = SimulatedReviewer(
        random.Random(f"{config.seed}-reviewer"), error_rate=config.error_rate
    )
    runs: list[ScenarioRecord] = []
    investigated: set[str] = set()
    every = timedelta(hours=1 / config.scenarios_per_hour)

    async def find_flag(flag_id: str) -> Flag | None:
        return sim.flags.get(flag_id)

    with tempfile.TemporaryDirectory(prefix="casefile-fastforward-") as folder:
        db = Database(Path(folder) / "world.db")
        await db.create_schema(fresh=True)
        events, accounts, ticks = EventStore(db), AccountStore(db), TickStore(db)
        lookup = MemoryLookup(memory, events, accounts, find_flag, MemoryConfig())
        investigator = Investigator(
            llm,
            InvestigationTools(events, accounts, ticks, memory=lookup),
            CaseValidator(events, accounts),
            limits,
        )

        async def checkpoint() -> None:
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
                if max_usd is not None and result.cost_usd >= max_usd:
                    result.stopped_early = f"stopped at ${result.cost_usd:.2f} (MAX_USD)"
                    return
                investigated.add(flag.flag_id)
                await investigate(flag)

        async def investigate(flag: Flag) -> None:
            outcome = await investigator.investigate(flag)
            result.investigated += 1
            result.lookups_with_precedents += any(
                entry.name == MEMORY_TOOL and entry.error is None and entry.summary[:2] != "0 "
                for entry in outcome.trace
            )
            for entry in outcome.trace:
                if entry.kind == "model" and llm.mode == "live":
                    result.cost_usd += pricing.usd(
                        entry.name, entry.input_tokens or 0, entry.output_tokens or 0
                    )
            if outcome.status not in WITH_REPORT or outcome.report is None:
                return
            now = sim.clock()
            case = CaseFile(
                case_id=sim.ids.new("case"),
                flag=flag,
                status=outcome.status,
                created_at=flag.created_at,
                updated_at=now,
                mode=llm.mode,
                model=llm.model,
                report=outcome.report,
                trace=outcome.trace,
                finished_at=now,
            )
            features = await flag_features(flag, events, accounts)
            await memory.save(record_of(case, features))
            verdict = reviewer.review(outcome.report, belongs_to(flag, runs), features)
            await memory.review(
                case.case_id, verdict.decision, verdict.reason, reviewer="simulated", at=now
            )
            result.remembered += 1
            if verdict.decision == "approve":
                result.approved += 1
            else:
                result.rejected += 1

        try:
            sim.run_for(config.warm_up_s)
            codes = list(CATALOGUE)
            for number in range(1, config.scenarios + 1):
                began = sim.clock()
                record, _ = sim.play(rng.choice(codes))
                runs.append(record)
                result.scenarios += 1
                await checkpoint()
                if result.stopped_early:
                    break
                sim.run_for(config.gap_s)
                quiet = every - (sim.clock() - began)
                if quiet > timedelta(0):
                    sim.clock.advance(quiet.total_seconds())
                if progress and number % 24 == 0:
                    print(
                        f"  {number}/{config.scenarios} scenarios, {result.remembered} remembered",
                        file=sys.stderr,
                        flush=True,
                    )
            await checkpoint()
        finally:
            await db.dispose()

    result.simulated_s = (sim.clock() - start).total_seconds()
    result.wall_s = time.perf_counter() - started
    return result


async def _main(options: argparse.Namespace) -> int:
    # Imported here: settings read .env, and only this command needs them.
    from app.config import get_settings
    from app.runtime import build_llm

    settings = get_settings()
    llm: LLMClient | None = None
    if options.agent == "live":
        llm = build_llm(settings, max_wait_s=LIVE_MAX_WAIT_S)
        if llm is None:
            print("make fastforward AGENT=live needs GEMINI_API_KEY in .env", file=sys.stderr)
            return 2
    config = FastForwardConfig(seed=options.seed, days=options.days, error_rate=options.error_rate)
    out = Path(options.out)
    with tempfile.TemporaryDirectory(prefix="casefile-memory-") as folder:
        memory = MemoryStore(Path(folder) / "learning.db")
        await memory.create_schema()
        try:
            result = await fast_forward(
                config,
                memory,
                llm,
                pricing=Pricing(
                    input_usd_per_million=settings.llm_usd_per_million_input_tokens,
                    output_usd_per_million=settings.llm_usd_per_million_output_tokens,
                ),
                limits=Limits(
                    max_tool_calls=settings.agent_max_tool_calls,
                    timeout_s=settings.agent_timeout_s,
                ),
                max_usd=options.max_usd,
                progress=True,
            )
            written = await export_seed(
                memory,
                out,
                made_by="make fastforward",
                seed=config.seed,
                days=config.days,
                agent=(llm or RuleBaseline()).model,
                reviewer="simulated",
                error_rate=config.error_rate,
            )
        finally:
            await memory.dispose()
    print(
        f"{result.scenarios} scenarios over {result.simulated_s / 86_400:.1f} simulated days "
        f"in {result.wall_s:.0f} s. {result.investigated} investigated, {written} remembered: "
        f"{result.approved} approved, {result.rejected} rejected by the simulated reviewer. "
        f"Cost ${result.cost_usd:.2f}."
    )
    if result.stopped_early:
        print(result.stopped_early, file=sys.stderr)
    print(f"Seed written to {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    from app.config import BACKEND

    parser = argparse.ArgumentParser(prog="make fastforward", description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=float, default=7.0)
    parser.add_argument("--agent", choices=["baseline", "live"], default="baseline")
    parser.add_argument("--seed", type=int, default=FAST_FORWARD_SEED)
    parser.add_argument("--error-rate", type=float, default=0.0)
    parser.add_argument("--max-usd", type=float, default=None)
    parser.add_argument("--out", default=str(BACKEND / "app" / "learning" / "seed" / "memory.json"))
    return asyncio.run(_main(parser.parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
