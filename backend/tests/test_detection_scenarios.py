"""The rules against the real scenarios, played into ordinary background traffic.

These tests live outside `app.detection`, so they may use the simulator: detection itself never
sees which accounts are fraudulent.
"""

import random
from collections.abc import Iterable
from datetime import timedelta

import pytest

from app.detection import Detector
from app.detection.data_rules import ActiveRule
from app.domain.events import Event
from app.domain.flags import Flag, Severity
from app.domain.ids import IdGenerator
from app.simulator.scenarios import ScenarioConfig
from app.simulator.scenarios.levels import LevelSpec
from tests.helpers import FakeClock
from tests.test_scenarios import FRAUD, LOOK_ALIKES, Stage
from tests.test_traffic import Sim

RULE_FOR = {"F1": "R1", "F2": "R2", "F3": "R3", "F4": "R4", "F5": "R5"}
LOOK_ALIKE_RULE = {"D1": "R1", "D2": "R2", "D3": "R5", "D4": "R4"}


class Watched:
    """A scenario played into background traffic, with a detector reading every event."""

    def __init__(
        self,
        code: str | LevelSpec,
        seed: int,
        warm_up_s: float = 60,
        data_rules: Iterable[ActiveRule] = (),
        switched_off: Iterable[str] = (),
    ) -> None:
        clock = FakeClock()
        config = ScenarioConfig(random_per_hour=0, max_active=9)
        self.stage = Stage(clock, seed=seed, traffic=True, config=config)
        profiles = [s.account for s in self.stage.world.states.values()]
        self.detector = Detector(
            IdGenerator(clock, random.Random(seed)),
            clock=clock,
            profiles=profiles,
            data_rules=data_rules,
            switched_off=switched_off,
        )
        self.dry_runs: list[Flag] = []
        self.flags: list[Flag] = []
        self._seen = 0
        for _ in range(round(warm_up_s / 0.1)):
            self._feed(self.stage.advance())
        self._before = len(self.flags)

        script = self.stage.start(code)
        played: list[Event] = []
        while not script.finished:
            events = self.stage.advance()
            played += events
            self._feed(events)
        for _ in range(50):  # five seconds more, for anything still on its way
            self._feed(self.stage.advance())
        self.accounts = set(script.account_ids)
        self.last_event = played[-1].occurred_at

    def _feed(self, scenario_events: list[Event]) -> None:
        self.detector.know(self.stage.world.drain_new_accounts())
        background = self.stage.background[self._seen :]
        self._seen = len(self.stage.background)
        for event in sorted(background + scenario_events, key=lambda e: e.event_id):
            self.flags += self.detector.process(event)
            self.dry_runs += self.detector.take_dry_runs()

    def on_scenario(self) -> list[Flag]:
        """Flags raised since the scenario started that touch its accounts."""
        return [
            f
            for f in self.flags[self._before :]
            if f.status == "open" and set(f.account_ids) & self.accounts
        ]


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("code", FRAUD)
def test_each_fraud_scenario_is_flagged_high_by_its_rule_within_five_seconds(
    code: str, seed: int
) -> None:
    watched = Watched(code, seed)

    mine = [f for f in watched.on_scenario() if f.rule_id == RULE_FOR[code]]
    high = [f for f in mine if f.severity is Severity.HIGH]
    assert high, [(f.rule_id, f.severity) for f in watched.on_scenario()]
    assert high[0].created_at <= watched.last_event + timedelta(seconds=5)
    assert set(high[-1].account_ids) <= watched.accounts
    if code in ("F2", "F3"):
        assert len(high[-1].account_ids) >= (3 if code == "F2" else 2)


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("code", LOOK_ALIKES)
def test_look_alikes_are_never_flagged_high(code: str, seed: int) -> None:
    watched = Watched(code, seed)

    assert all(f.severity is not Severity.HIGH for f in watched.on_scenario())


@pytest.mark.parametrize("code", ["D2", "D3", "D4"])
def test_the_rules_are_loose_enough_to_flag_look_alikes_for_the_agent_to_clear(
    code: str,
) -> None:
    watched = Watched(code, seed=0)

    mine = [f for f in watched.on_scenario() if f.rule_id == LOOK_ALIKE_RULE[code]]
    assert [f.severity for f in mine] == [Severity.LOW]


def test_the_lucky_winner_is_flagged_some_of_the_time() -> None:
    flagged = [
        any(f.rule_id == "R1" for f in Watched("D1", seed).on_scenario()) for seed in range(12)
    ]

    assert 0 < sum(flagged) < len(flagged)


def test_ordinary_traffic_raises_only_a_few_low_or_medium_flags() -> None:
    # Real speed: one background event every 0.2 to 0.5 seconds, for an hour.
    clock = FakeClock()
    sim = Sim(clock, seed=1, size=200)
    detector = Detector(
        IdGenerator(clock, random.Random(1)),
        clock=clock,
        profiles=[s.account for s in sim.world.states.values()],
    )
    flags: list[Flag] = []
    for _ in range(round(3600 / 0.3)):
        clock.advance(0.3)
        event = sim.traffic.step(clock())
        detector.know(sim.world.drain_new_accounts())
        if event is not None:
            flags += detector.process(event)

    raised = [f for f in flags if f.status == "open"]
    assert len(raised) <= 15  # measured at 4 to 8 an hour
    assert all(f.severity is not Severity.HIGH for f in raised)
