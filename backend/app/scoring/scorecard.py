"""How well the rules and the agent do against the simulator's ground truth (brief, section 9).

The same calculation serves the live panel (`GET /api/scorecard`) and the offline evaluation
(`make eval`). Definitions:

- A flag belongs to a scenario run when it names one of the run's accounts and was raised
  between the run's start and `GRACE` after its end (a running scenario has no end yet).
- Rule recall: finished fraud runs with at least one flag, superseded ones included (the
  scenario was caught; a stronger flag replaced the first).
- Rule precision: standing flags (not superseded) that belong to a fraud run. Look-alikes and
  ordinary traffic count against it, and the rules flag look-alikes on purpose (graded low),
  so precision is also given for high flags alone.
- Typology accuracy: case files with a report on finished fraud runs, typology right.
- False-alarm rate: case files with a report on finished look-alike runs that recommend
  anything stronger than `monitor` (acceptance criterion 3).
- First-pass validation: investigations that submitted a case file, first one accepted.
- Latency: median seconds from a fraud run's last event to its case file being finished. A rule
  can fire before that event; a case file finished before it too counts as 0, since nobody
  waited. Recorded runs are not timed: a replay takes no model time.
- Tokens and cost: per investigated case (at least one model turn). Cost uses `Pricing`
  (set it to zero on the free tier) and counts live runs only: scripted and recorded turns
  never reach the provider. Each model turn is priced at the rates of the model that made it,
  since a visitor's key may be for another provider; these are list prices, with no discount
  for cached input.
"""

import statistics
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from pydantic import BaseModel, computed_field

from app.domain.cases import CaseFile, RecommendedAction
from app.domain.flags import Flag, Severity
from app.simulator.ground_truth import ScenarioRecord

GRACE = timedelta(seconds=30)
WITH_REPORT = frozenset({"awaiting_review", "approved", "rejected"})
STRONGER_THAN_MONITOR: frozenset[RecommendedAction] = frozenset(
    {"request_documents", "hold_withdrawal", "restrict_account", "escalate"}
)


@dataclass(frozen=True)
class Pricing:
    """US dollars per million tokens. Thought tokens are billed as output."""

    input_usd_per_million: float = 0.0
    output_usd_per_million: float = 0.0
    # Models with prices of their own (input, output), by the name in the trace: a visitor's
    # key may be for another provider than the site's.
    by_model: Mapping[str, tuple[float, float]] = field(default_factory=dict)

    @property
    def priced(self) -> bool:
        return self.input_usd_per_million > 0 or self.output_usd_per_million > 0

    def usd(self, model: str | None, tokens_in: int, tokens_out: int) -> float:
        usd_in, usd_out = self.by_model.get(
            model or "", (self.input_usd_per_million, self.output_usd_per_million)
        )
        return (tokens_in * usd_in + tokens_out * usd_out) / 1e6


class Rate(BaseModel):
    hits: int
    total: int

    @computed_field  # type: ignore[prop-decorator]
    @property
    def value(self) -> float | None:
        return self.hits / self.total if self.total else None


class Scorecard(BaseModel):
    fraud_runs: int
    look_alike_runs: int
    flags: int
    rule_recall: Rate
    rule_precision: Rate
    high_flag_precision: Rate
    typology_accuracy: Rate
    false_alarm_rate: Rate
    first_pass_valid: Rate
    median_seconds_to_case_file: float | None
    timed_cases: int
    investigations: int
    avg_tokens_per_case: float | None
    avg_cost_per_case_usd: float | None
    priced: bool
    # Investigated cases by how they were produced: live, recorded or scripted.
    agent_modes: dict[str, int]


def _rate(results: Sequence[bool]) -> Rate:
    return Rate(hits=sum(results), total=len(results))


def _belongs(flag: Flag, run: ScenarioRecord) -> bool:
    if not set(flag.account_ids) & set(run.account_ids):
        return False
    if flag.created_at < run.started_at:
        return False
    return run.finished_at is None or flag.created_at <= run.finished_at + GRACE


def _run_of(flag: Flag, runs: Sequence[ScenarioRecord]) -> ScenarioRecord | None:
    return next((run for run in runs if _belongs(flag, run)), None)


def score(
    *,
    runs: Sequence[ScenarioRecord],
    flags: Sequence[Flag],
    cases: Sequence[CaseFile],
    last_event_at: dict[str, datetime],
    pricing: Pricing,
) -> Scorecard:
    runs = sorted(runs, key=lambda r: (r.started_at, r.run_id))
    finished = [run for run in runs if run.finished_at is not None]
    fraud = [run for run in finished if run.fraud]
    look_alikes = [run for run in finished if not run.fraud]
    standing = [flag for flag in flags if flag.status != "superseded"]

    def points_at_fraud(flag: Flag) -> bool:
        run = _run_of(flag, runs)
        return run is not None and run.fraud

    recall = [any(_belongs(flag, run) for flag in flags) for run in fraud]
    precision = [points_at_fraud(flag) for flag in standing]
    high = [points_at_fraud(flag) for flag in standing if flag.severity is Severity.HIGH]

    typology: list[bool] = []
    false_alarms: list[bool] = []
    seconds: list[float] = []
    for case in cases:
        if case.status not in WITH_REPORT or case.report is None:
            continue
        run = _run_of(case.flag, finished)
        if run is None:
            continue
        if run.fraud:
            typology.append(case.report.typology == run.typology)
            last = last_event_at.get(run.run_id)
            if case.mode != "recorded" and last is not None and case.finished_at is not None:
                seconds.append(max(0.0, (case.finished_at - last).total_seconds()))
        else:
            false_alarms.append(case.report.recommended_action in STRONGER_THAN_MONITOR)

    first_pass: list[bool] = []
    tokens: list[int] = []
    costs: list[float] = []
    modes: Counter[str] = Counter()
    for case in cases:
        validations = [entry for entry in case.trace if entry.kind == "validation"]
        if validations:
            first_pass.append(validations[0].error is None)
        turns = [entry for entry in case.trace if entry.kind == "model"]
        if turns:
            used_in = sum(t.input_tokens or 0 for t in turns)
            used_out = sum(t.output_tokens or 0 for t in turns)
            tokens.append(used_in + used_out)
            # Scripted and recorded turns never reach the provider, so they cost nothing.
            billed = case.mode == "live"
            costs.append(
                sum(pricing.usd(t.name, t.input_tokens or 0, t.output_tokens or 0) for t in turns)
                if billed
                else 0.0
            )
            modes[case.mode or "unknown"] += 1

    investigations = len(tokens)
    avg_tokens = avg_cost = None
    if investigations:
        avg_tokens = sum(tokens) / investigations
        avg_cost = sum(costs) / investigations

    return Scorecard(
        fraud_runs=len(fraud),
        look_alike_runs=len(look_alikes),
        flags=len(standing),
        rule_recall=_rate(recall),
        rule_precision=_rate(precision),
        high_flag_precision=_rate(high),
        typology_accuracy=_rate(typology),
        false_alarm_rate=_rate(false_alarms),
        first_pass_valid=_rate(first_pass),
        median_seconds_to_case_file=statistics.median(seconds) if seconds else None,
        timed_cases=len(seconds),
        investigations=investigations,
        avg_tokens_per_case=avg_tokens,
        avg_cost_per_case_usd=avg_cost,
        priced=pricing.priced,
        agent_modes=dict(modes),
    )
