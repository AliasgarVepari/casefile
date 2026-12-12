"""The scorecard for the running world, read from the database on request."""

from app.scoring.scorecard import Pricing, Scorecard, score
from app.simulator.ground_truth import GroundTruthStore
from app.store import CaseStore, EventStore, FlagStore

# Far more than a demo world holds between resets; the scorecard reads everything.
_ALL = 100_000


async def live_scorecard(
    ground_truth: GroundTruthStore,
    flags: FlagStore,
    cases: CaseStore,
    events: EventStore,
    pricing: Pricing,
) -> Scorecard:
    runs = await ground_truth.all()
    last_ids = {run.run_id: run.event_ids[-1] for run in runs if run.event_ids}
    last_events = await events.get_many(last_ids.values())
    times = {event.event_id: event.occurred_at for event in last_events}
    return score(
        runs=runs,
        flags=await flags.list(limit=_ALL),
        cases=await cases.list(limit=_ALL),
        last_event_at={run_id: times[e] for run_id, e in last_ids.items() if e in times},
        pricing=pricing,
    )
