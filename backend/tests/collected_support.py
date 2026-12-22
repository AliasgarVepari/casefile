"""A world's worth of collected data, for backtests and rule proposals: background traffic with
scenarios played into it, written to a learning database as the collected-data writer would."""

from pathlib import Path

from app.domain.accounts import Account
from app.domain.events import Event
from app.learning.collected import CollectedData
from app.learning.db import learning_engine
from app.simulator.scenarios.levels import LEVELS
from tests.test_detection_scenarios import Watched


class Played(Watched):
    """Watched, keeping every event it fed the detector."""

    def __init__(self, code: str, seed: int, warm_up_s: float = 60) -> None:
        self.fed: list[Event] = []
        spec = LEVELS.get(code, code)
        super().__init__(spec, seed, warm_up_s=warm_up_s)  # type: ignore[arg-type]

    def _feed(self, scenario_events: list[Event]) -> None:
        background = self.stage.background[self._seen :]
        self.fed += background + scenario_events
        super()._feed(scenario_events)

    def all_accounts(self) -> list[Account]:
        return [state.account for state in self.stage.world.states.values()]


async def collected_from(
    path: Path, plays: list[Played], *, max_events: int = 1_000_000
) -> CollectedData:
    collected = CollectedData(learning_engine(path), max_events=max_events)
    await collected.create_schema()
    for played in plays:
        await collected.add_accounts(played.all_accounts())
        await collected.add_events(sorted(played.fed, key=lambda e: e.event_id))
    return collected
