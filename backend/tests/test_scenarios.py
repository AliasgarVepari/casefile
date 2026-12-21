import random
from collections import Counter, defaultdict
from datetime import timedelta

import pytest

from app.bus import InMemoryBus
from app.domain.events import Event, EventType
from app.domain.ids import IdGenerator
from app.market import PriceBook, RandomWalkFeed, SymbolSpec
from app.simulator import AccountFactory, BackgroundTraffic, World
from app.simulator.scenarios import (
    CATALOGUE,
    ScenarioConfig,
    ScenarioDirector,
    ScenarioUnavailable,
    Script,
    UnknownScenario,
)
from app.simulator.scenarios.levels import LevelSpec
from tests.helpers import FakeClock

FRAUD = ("F1", "F2", "F3", "F4", "F5")
LOOK_ALIKES = ("D1", "D2", "D3", "D4")
EVERY = FRAUD + LOOK_ALIKES
SPECS = (
    SymbolSpec(symbol="R_50", start=80.0, pip_size=4, volatility=0.0005),
    SymbolSpec(symbol="R_75", start=40_000.0, pip_size=4, volatility=0.0005),
    SymbolSpec(symbol="R_100", start=500.0, pip_size=2, volatility=0.0005),
)
NEEDS_A_SESSION = {
    EventType.TRADE_OPENED,
    EventType.DEPOSIT_ATTEMPT,
    EventType.WITHDRAWAL_REQUESTED,
    EventType.CREDENTIALS_CHANGED,
}
DT = 0.1


class Stage:
    """A world with moving prices and a director, driven by a fake clock."""

    def __init__(
        self,
        clock: FakeClock,
        seed: int = 1,
        *,
        prices: bool = True,
        traffic: bool = False,
        config: ScenarioConfig | None = None,
    ) -> None:
        rng = random.Random(seed)
        self.clock = clock
        self.prices = PriceBook()
        self.feed = RandomWalkFeed(SPECS, self.prices, InMemoryBus(), clock=clock, rng=rng)
        self.has_prices = prices
        if prices:
            self.move_prices()
        factory = AccountFactory(rng, clock)
        self.world = World(factory.generate(200), factory, rng)
        ids = IdGenerator(clock, random.Random(seed))
        self.director = ScenarioDirector(
            self.world,
            self.prices,
            ids,
            rng=random.Random(seed + 1000),
            config=config or ScenarioConfig(random_per_hour=0),
        )
        self.traffic = (
            BackgroundTraffic(self.world, self.prices, InMemoryBus(), ids, clock=clock, rng=rng)
            if traffic
            else None
        )
        self.background: list[Event] = []

    def move_prices(self) -> None:
        for spec in SPECS:
            self.prices.update(self.feed.next_tick(spec.symbol))

    def advance(self) -> list[Event]:
        """One tenth of a second: prices move, background acts, due scenario steps run."""
        self.clock.advance(DT)
        if self.has_prices:
            self.move_prices()
        if self.traffic is not None:
            event = self.traffic.step(self.clock())
            if event is not None:
                self.background.append(event)
        return self.director.step(self.clock()).events

    def start(self, scenario: str | LevelSpec) -> Script:
        """A catalogue scenario by its code, or one of the harder ones not in the catalogue."""
        if isinstance(scenario, str):
            return self.director.start(scenario, self.clock())
        return self.director.start_spec(scenario, self.clock())

    def play(self, scenario: str | LevelSpec) -> tuple[Script, list[Event]]:
        code = scenario if isinstance(scenario, str) else scenario.code
        script = self.start(scenario)
        events: list[Event] = []
        for _ in range(round(120 / DT)):
            events += self.advance()
            if script.finished:
                break
        assert script.finished, f"{code} did not finish within two minutes"
        return script, events


def of_type(events: list[Event], *types: EventType) -> list[Event]:
    return [e for e in events if e.type in types]


def seconds(a: Event, b: Event) -> float:
    return (b.occurred_at - a.occurred_at).total_seconds()


# --- what every scenario must do ---


@pytest.mark.parametrize("code", EVERY)
def test_a_scenario_plays_out_over_twenty_to_forty_seconds(clock: FakeClock, code: str) -> None:
    start = clock()
    _, events = Stage(clock).play(code)

    assert events
    assert events[0].occurred_at - start < timedelta(seconds=1)
    assert 20 <= (events[-1].occurred_at - start).total_seconds() <= 40


@pytest.mark.parametrize("code", EVERY)
def test_a_scenarios_events_are_on_its_own_accounts_and_recorded_as_ground_truth(
    clock: FakeClock, code: str
) -> None:
    stage = Stage(clock)
    script, events = stage.play(code)

    record = script.record(finished_at=clock())
    spec = CATALOGUE[code]
    assert record.scenario == code
    assert record.fraud is (code in FRAUD)
    assert record.typology == spec.typology
    assert record.origin == "injected"
    assert record.event_ids == [e.event_id for e in events]
    assert {e.account_id for e in events} == set(record.account_ids)
    assert record.finished_at == clock()
    assert all(account_id in stage.world.states for account_id in record.account_ids)


@pytest.mark.parametrize("code", EVERY)
def test_in_a_scenario_nobody_acts_before_logging_in(clock: FakeClock, code: str) -> None:
    _, events = Stage(clock).play(code)

    logged_in: set[str] = set()
    for event in events:
        if event.type in (EventType.LOGIN, EventType.ACCOUNT_OPENED):
            logged_in.add(event.account_id)
        elif event.type in NEEDS_A_SESSION:
            assert event.account_id in logged_in, event


@pytest.mark.parametrize("code", EVERY)
def test_every_scenario_trade_settles_once_after_its_duration(clock: FakeClock, code: str) -> None:
    _, events = Stage(clock).play(code)

    opened = {e.data.trade_id: e for e in of_type(events, EventType.TRADE_OPENED)}
    settled = of_type(events, EventType.TRADE_SETTLED)
    assert Counter(e.data.trade_id for e in settled) == Counter(set(opened))
    for event in settled:
        origin = opened[event.data.trade_id]
        assert event.data.opened_event_id == origin.event_id
        assert event.account_id == origin.account_id
        assert seconds(origin, event) >= origin.data.duration_s


@pytest.mark.parametrize("code", EVERY)
def test_accounts_are_reserved_while_a_scenario_runs_and_released_after(
    clock: FakeClock, code: str
) -> None:
    stage = Stage(clock)
    script = stage.director.start(code, clock())
    assert set(script.account_ids) <= stage.world.reserved

    while not script.finished:
        stage.advance()

    assert not stage.world.reserved
    assert all(stage.world.states[a].session is None for a in script.account_ids)


@pytest.mark.parametrize("code", EVERY)
def test_the_same_seed_replays_the_same_scenario(code: str) -> None:
    first = Stage(FakeClock(), seed=3).play(code)[1]
    second = Stage(FakeClock(), seed=3).play(code)[1]
    other = Stage(FakeClock(), seed=4).play(code)[1]

    assert first == second
    assert [e.payload for e in first] != [e.payload for e in other]


@pytest.mark.parametrize("code", EVERY)
def test_balances_never_go_negative(clock: FakeClock, code: str) -> None:
    stage = Stage(clock)
    script = stage.director.start(code, clock())
    while not script.finished:
        stage.advance()
        states = [stage.world.states.get(a) for a in script.account_ids]
        assert all(state.balance >= 0 for state in states if state is not None)


# --- what makes each one what it is ---


def test_f1_low_trade_cash_out(clock: FakeClock) -> None:
    for seed in range(5):
        _, events = Stage(FakeClock(), seed=seed).play("F1")

        assert events[0].type is EventType.ACCOUNT_OPENED
        deposits = of_type(events, EventType.DEPOSIT_ATTEMPT)
        assert len(deposits) == 1 and deposits[0].data.status == "succeeded"
        deposit = deposits[0].data
        [withdrawal_event] = of_type(events, EventType.WITHDRAWAL_REQUESTED)
        withdrawal = withdrawal_event.data
        assert withdrawal.method != deposit.method
        assert withdrawal.destination_fp != deposit.instrument_fp
        assert withdrawal.amount >= 0.8 * deposit.amount
        assert seconds(deposits[0], withdrawal_event) <= 35
        stakes = [e.data.stake for e in of_type(events, EventType.TRADE_OPENED)]
        assert len(stakes) <= 2
        assert sum(stakes) <= 0.05 * deposit.amount


def test_f2_bonus_abuse_ring(clock: FakeClock) -> None:
    links = set()
    for seed in range(8):
        _, events = Stage(FakeClock(), seed=seed).play("F2")

        opened = of_type(events, EventType.ACCOUNT_OPENED)
        accounts = {e.account_id for e in opened}
        assert len(accounts) >= 3
        bonuses = Counter(e.account_id for e in of_type(events, EventType.BONUS_CREDITED))
        assert bonuses == Counter(dict.fromkeys(accounts, 1))
        devices = {e.data.device_fp for e in opened}
        instruments = defaultdict(set)
        for e in of_type(events, EventType.DEPOSIT_ATTEMPT):
            instruments[e.data.instrument_fp].add(e.account_id)
        shares_device = len(devices) == 1
        shares_instrument = any(owners == accounts for owners in instruments.values())
        assert shares_device or shares_instrument
        links.add("device" if shares_device else "instrument")
    assert links == {"device", "instrument"}  # both kinds of ring appear


def test_f3_mirror_trading(clock: FakeClock) -> None:
    for seed in range(5):
        _, events = Stage(FakeClock(), seed=seed).play("F3")

        accounts = sorted({e.account_id for e in events})
        assert len(accounts) == 2
        opened = of_type(events, EventType.TRADE_OPENED)
        pairs = mirrored_pairs(opened)
        assert len(pairs) >= 4
        assert len(pairs) * 2 == len(opened)  # every trade has its mirror
        assert {frozenset((a.account_id, b.account_id)) for a, b in pairs} == {frozenset(accounts)}


def mirrored_pairs(opened: list[Event]) -> list[tuple[Event, Event]]:
    pairs = []
    for i, a in enumerate(opened):
        for b in opened[i + 1 :]:
            if (
                a.account_id != b.account_id
                and a.data.symbol == b.data.symbol
                and a.data.stake == b.data.stake
                and a.data.direction != b.data.direction
                and seconds(a, b) <= 2
            ):
                pairs.append((a, b))
    return pairs


def test_f4_card_testing(clock: FakeClock) -> None:
    for seed in range(5):
        stage = Stage(FakeClock(), seed=seed)
        _, events = stage.play("F4")

        deposits = of_type(events, EventType.DEPOSIT_ATTEMPT)
        failed = [e for e in deposits if e.data.status == "failed"]
        succeeded = [e for e in deposits if e.data.status == "succeeded"]
        assert len(failed) >= 5
        assert len({e.data.instrument_fp for e in failed}) == len(failed)
        assert len(succeeded) == 1
        assert deposits[-1] is succeeded[0]
        assert succeeded[0].data.instrument_fp not in {e.data.instrument_fp for e in failed}
        assert seconds(failed[0], failed[-1]) <= 30
        assert all(e.data.method == "card" for e in deposits)


def test_f5_account_takeover(clock: FakeClock) -> None:
    for seed in range(5):
        stage = Stage(FakeClock(), seed=seed)
        script, events = stage.play("F5")

        [account_id] = script.account_ids
        account = stage.world.states[account_id].account
        login = events[0]
        assert login.type is EventType.LOGIN
        assert login.data.device_fp not in account.devices
        assert login.data.country != account.country
        assert login.data.ip != account.home_ip
        changes = of_type(events, EventType.CREDENTIALS_CHANGED)
        assert changes
        assert all(
            (c.data.device_fp, c.data.ip) == (login.data.device_fp, login.data.ip) for c in changes
        )
        [withdrawal] = of_type(events, EventType.WITHDRAWAL_REQUESTED)
        assert withdrawal.occurred_at > changes[-1].occurred_at
        on_file = {i.fingerprint for i in account.instruments}
        assert withdrawal.data.destination_fp not in on_file
        assert withdrawal.data.amount > 0


def test_d1_lucky_winner(clock: FakeClock) -> None:
    for seed in range(5):
        _, events = Stage(FakeClock(), seed=seed).play("D1")

        [deposit] = of_type(events, EventType.DEPOSIT_ATTEMPT)
        opened = of_type(events, EventType.TRADE_OPENED)
        [withdrawal] = of_type(events, EventType.WITHDRAWAL_REQUESTED)
        assert deposit.data.status == "succeeded"
        assert len(opened) >= 6
        assert sum(e.data.stake for e in opened) >= 0.5 * deposit.data.amount
        assert withdrawal.data.destination_fp == deposit.data.instrument_fp
        assert withdrawal.data.method == deposit.data.method
        # Withdrawn soon after depositing, as in a cash-out; the heavy trading is the difference.
        assert seconds(deposit, withdrawal) <= 35
        assert withdrawal.data.amount >= 0.8 * deposit.data.amount


def test_d2_household(clock: FakeClock) -> None:
    for seed in range(5):
        _, events = Stage(FakeClock(), seed=seed).play("D2")

        accounts = {e.account_id for e in events}
        assert len(accounts) == 2
        assert not of_type(events, EventType.BONUS_CREDITED)
        arrivals = of_type(events, EventType.LOGIN, EventType.ACCOUNT_OPENED)
        assert {e.account_id for e in arrivals} == accounts
        assert len({(e.data.device_fp, e.data.ip) for e in arrivals}) == 1
        opened = of_type(events, EventType.TRADE_OPENED)
        assert {e.account_id for e in opened} == accounts
        assert mirrored_pairs(opened) == []


def test_d3_traveller(clock: FakeClock) -> None:
    for seed in range(5):
        stage = Stage(FakeClock(), seed=seed)
        script, events = stage.play("D3")

        [account_id] = script.account_ids
        account = stage.world.states[account_id].account
        [login] = of_type(events, EventType.LOGIN)
        assert login is events[0]
        assert login.data.country != account.country
        assert login.data.device_fp in account.devices
        assert not of_type(events, EventType.CREDENTIALS_CHANGED)
        [withdrawal] = of_type(events, EventType.WITHDRAWAL_REQUESTED)
        assert withdrawal.data.destination_fp in {i.fingerprint for i in account.instruments}


def test_d4_fumbled_card(clock: FakeClock) -> None:
    for seed in range(5):
        stage = Stage(FakeClock(), seed=seed)
        script, events = stage.play("D4")

        [account_id] = script.account_ids
        account = stage.world.states[account_id].account
        deposits = of_type(events, EventType.DEPOSIT_ATTEMPT)
        assert [e.data.status for e in deposits] == ["failed"] * 3 + ["succeeded"]
        assert len({e.data.instrument_fp for e in deposits}) == 1
        assert deposits[0].data.instrument_fp in {i.fingerprint for i in account.instruments}


# --- the director ---


def test_scenarios_reuse_no_account_another_scenario_is_using(clock: FakeClock) -> None:
    stage = Stage(clock, config=ScenarioConfig(random_per_hour=0, max_active=9))

    scripts = [stage.director.start(code, clock()) for code in EVERY]

    accounts = [a for s in scripts for a in s.account_ids]
    assert len(accounts) == len(set(accounts))


def test_background_traffic_does_not_touch_a_scenarios_accounts(clock: FakeClock) -> None:
    stage = Stage(clock, traffic=True, config=ScenarioConfig(random_per_hour=0, max_active=9))
    for _ in range(3000):  # five minutes of ordinary life first
        stage.advance()
    stage.background.clear()

    scripts = [stage.director.start(code, clock()) for code in EVERY]
    scenario_events: list[Event] = []
    while not all(s.finished for s in scripts):
        scenario_events += stage.advance()

    ours = {a for s in scripts for a in s.account_ids}
    touched = {e.account_id for e in stage.background if e.type is not EventType.TRADE_SETTLED}
    assert not touched & ours
    assert stage.background  # background carried on meanwhile
    ids = [e.event_id for e in sorted(stage.background + scenario_events, key=lambda e: e.event_id)]
    assert len(ids) == len(set(ids))


def test_an_unknown_scenario_is_refused(clock: FakeClock) -> None:
    with pytest.raises(UnknownScenario):
        Stage(clock).director.start("F9", clock())


def test_scenarios_that_trade_wait_for_prices(clock: FakeClock) -> None:
    stage = Stage(clock, prices=False)

    for code in ("F3", "D1", "D2"):
        with pytest.raises(ScenarioUnavailable):
            stage.director.start(code, clock())
    assert not stage.world.reserved


def test_only_so_many_scenarios_run_at_once(clock: FakeClock) -> None:
    stage = Stage(clock, config=ScenarioConfig(random_per_hour=0, max_active=2))
    stage.director.start("F1", clock())
    stage.director.start("D4", clock())

    with pytest.raises(ScenarioUnavailable):
        stage.director.start("F5", clock())
    assert len(stage.director.active) == 2


def test_the_director_reports_scenarios_starting_and_finishing(clock: FakeClock) -> None:
    stage = Stage(clock)
    script = stage.director.start("D3", clock())

    finished = []
    while not finished:
        clock.advance(DT)
        stage.move_prices()
        result = stage.director.step(clock())
        finished += result.finished

    assert finished == [script]
    assert stage.director.active == []


def test_scenarios_also_happen_at_random_at_a_low_rate(clock: FakeClock) -> None:
    # Kept at level 1; moving up is tested in tests/test_scenario_levels.py.
    config = ScenarioConfig(random_per_hour=6, max_active=4, level_after=0)
    stage = Stage(clock, config=config)

    started: list[Script] = []
    for _ in range(round(10 * 3600 / 1.0)):  # ten hours, a second at a time
        clock.advance(1.0)
        stage.move_prices()
        started += stage.director.step(clock()).started

    assert 35 <= len(started) <= 90  # about sixty expected
    assert {s.origin for s in started} == {"random"}
    assert {s.spec.code for s in started} == set(EVERY)


def test_the_catalogue_describes_every_scenario() -> None:
    assert list(CATALOGUE) == list(EVERY)
    for code, spec in CATALOGUE.items():
        assert spec.code == code
        assert spec.name and spec.description
        assert spec.fraud is code.startswith("F")
        assert (spec.typology == "no_fraud_found") is code.startswith("D")
