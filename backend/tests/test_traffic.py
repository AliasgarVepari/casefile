import asyncio
import random
from collections import Counter, defaultdict

import pytest

from app.bus import InMemoryBus
from app.bus.topics import ACCOUNTS, EVENTS
from app.domain.events import Event, EventType
from app.domain.ids import IdGenerator
from app.domain.market import Tick
from app.market import PriceBook
from app.simulator import AccountFactory, BackgroundTraffic, TrafficConfig, World
from tests.helpers import FakeClock

NEEDS_A_SESSION = {
    EventType.TRADE_OPENED,
    EventType.DEPOSIT_ATTEMPT,
    EventType.WITHDRAWAL_REQUESTED,
    EventType.CREDENTIALS_CHANGED,
}


def set_price(book: PriceBook, quote: float, symbol: str = "R_50") -> None:
    book.update(
        Tick(
            symbol=symbol,
            quote=quote,
            bid=quote - 0.01,
            ask=quote + 0.01,
            epoch=0,
            pip_size=2,
            source="simulated",
        )
    )


class Sim:
    def __init__(
        self, clock: FakeClock, seed: int = 1, size: int = 60, bus: InMemoryBus | None = None
    ):
        rng = random.Random(seed)
        self.clock = clock
        self.prices = PriceBook()
        set_price(self.prices, 100.0)
        factory = AccountFactory(rng, clock)
        self.world = World(factory.generate(size), factory, rng)
        self.initial_ids = set(self.world.states)
        self.traffic = BackgroundTraffic(
            self.world,
            self.prices,
            bus or InMemoryBus(),
            IdGenerator(clock, random.Random(seed)),
            clock=clock,
            rng=rng,
        )

    def run(self, seconds: float, dt: float = 0.3) -> list[Event]:
        events = []
        for _ in range(round(seconds / dt)):
            self.clock.advance(dt)
            event = self.traffic.step(self.clock())
            if event is not None:
                events.append(event)
            assert all(s.balance >= 0 for s in self.world.states.values())
        return events


def of_type(events: list[Event], event_type: EventType) -> list[Event]:
    return [e for e in events if e.type is event_type]


def test_every_step_produces_an_event_and_all_ordinary_types_appear(clock: FakeClock) -> None:
    sim = Sim(clock)

    events = sim.run(1200)

    assert len(events) == 4000
    assert {e.type for e in events} == set(EventType)


def test_nobody_acts_before_logging_in(clock: FakeClock) -> None:
    events = Sim(clock).run(600)

    logged_in: set[str] = set()
    for event in events:
        if event.type in (EventType.LOGIN, EventType.ACCOUNT_OPENED):
            logged_in.add(event.account_id)
        elif event.type in NEEDS_A_SESSION:
            assert event.account_id in logged_in, event


def test_ordinary_logins_come_from_the_accounts_own_device_ip_and_country(
    clock: FakeClock,
) -> None:
    sim = Sim(clock)

    for event in of_type(sim.run(600), EventType.LOGIN):
        account = sim.world.states[event.account_id].account
        assert event.payload["device_fp"] in account.devices
        assert event.payload["ip"] == account.home_ip
        assert event.payload["country"] == account.country


def test_trades_are_priced_from_the_price_book(clock: FakeClock) -> None:
    sim = Sim(clock)
    sim.run(300)
    set_price(sim.prices, 123.45)

    opened = of_type(sim.run(30), EventType.TRADE_OPENED)

    assert opened
    assert all(e.payload["entry_quote"] == 123.45 for e in opened)
    assert all(e.payload["symbol"] == "R_50" for e in opened)


def test_no_trades_are_opened_while_there_are_no_prices(clock: FakeClock) -> None:
    sim = Sim(clock)
    sim.traffic.prices = PriceBook()

    assert not of_type(sim.run(60), EventType.TRADE_OPENED)


def test_every_trade_settles_exactly_once_after_its_duration(clock: FakeClock) -> None:
    sim = Sim(clock)
    events = sim.run(600)

    opened = {e.payload["trade_id"]: e for e in of_type(events, EventType.TRADE_OPENED)}
    settled = Counter(e.payload["trade_id"] for e in of_type(events, EventType.TRADE_SETTLED))
    cutoff = clock().timestamp() - 30  # anything opened this long ago must be settled by now

    assert max(settled.values()) == 1
    for trade_id, event in opened.items():
        if event.occurred_at.timestamp() < cutoff:
            assert settled[trade_id] == 1
    for event in of_type(events, EventType.TRADE_SETTLED):
        origin = opened[event.payload["trade_id"]]
        assert event.payload["opened_event_id"] == origin.event_id
        assert event.account_id == origin.account_id
        elapsed = (event.occurred_at - origin.occurred_at).total_seconds()
        assert elapsed >= origin.payload["duration_s"]


def test_a_trade_pays_out_only_when_the_price_moved_its_way(clock: FakeClock) -> None:
    sim = Sim(clock)
    sim.run(300)  # let accounts log in; the price stays at 100.0 throughout
    # Trades last at least 5 seconds, so none opened in this window settles inside it.
    opened = {e.payload["trade_id"]: e for e in of_type(sim.run(4.5), EventType.TRADE_OPENED)}
    assert {e.payload["direction"] for e in opened.values()} == {"up", "down"}

    set_price(sim.prices, 101.0)  # every one of those trades was opened at 100.0
    settled = [
        e for e in of_type(sim.run(40), EventType.TRADE_SETTLED) if e.payload["trade_id"] in opened
    ]

    assert len(settled) == len(opened)
    for event in settled:
        origin = opened[event.payload["trade_id"]].payload
        expected = round(origin["stake"] * 1.95, 2) if origin["direction"] == "up" else 0
        assert event.payload["payout"] == expected
        assert event.payload["exit_quote"] == 101.0


def test_a_flat_price_is_a_loss(clock: FakeClock) -> None:
    settled = of_type(Sim(clock).run(120), EventType.TRADE_SETTLED)

    assert settled
    assert all(e.payload["payout"] == 0 for e in settled)


def test_deposits_use_the_accounts_own_instruments_and_a_few_fail(clock: FakeClock) -> None:
    sim = Sim(clock)

    deposits = of_type(sim.run(1200), EventType.DEPOSIT_ATTEMPT)

    for event in deposits:
        own = {
            i.fingerprint: i.method for i in sim.world.states[event.account_id].account.instruments
        }
        assert own[event.payload["instrument_fp"]] == event.payload["method"]
    failed = [e for e in deposits if e.payload["status"] == "failed"]
    assert 0 < len(failed) < len(deposits) / 4
    assert all(e.payload["failure_reason"] for e in failed)
    assert all(e.payload["failure_reason"] is None for e in deposits if e not in failed)


def test_ordinary_withdrawals_go_back_to_where_the_money_came_from(clock: FakeClock) -> None:
    sim = Sim(clock)
    last_deposit: dict[str, str] = {}
    withdrawals = 0

    for event in sim.run(1200):
        account = sim.world.states[event.account_id].account
        if event.type is EventType.DEPOSIT_ATTEMPT and event.payload["status"] == "succeeded":
            last_deposit[event.account_id] = event.payload["instrument_fp"]
        elif event.type is EventType.WITHDRAWAL_REQUESTED:
            withdrawals += 1
            expected = last_deposit.get(event.account_id, account.instruments[0].fingerprint)
            assert event.payload["destination_fp"] == expected
            methods = {i.fingerprint: i.method for i in account.instruments}
            assert event.payload["method"] == methods[expected]
            assert event.payload["status"] == "pending"

    assert withdrawals > 20


def test_new_signups_are_announced_and_get_at_most_one_bonus(clock: FakeClock) -> None:
    sim = Sim(clock)
    events = sim.run(3600)

    opened = of_type(events, EventType.ACCOUNT_OPENED)
    bonuses = Counter(e.account_id for e in of_type(events, EventType.BONUS_CREDITED))
    announced = sim.world.drain_new_accounts()

    assert opened
    assert [a.account_id for a in announced] == [e.account_id for e in opened]
    assert not {e.account_id for e in opened} & sim.initial_ids
    assert bonuses and set(bonuses) <= {e.account_id for e in opened}
    assert max(bonuses.values()) == 1
    assert sim.world.drain_new_accounts() == []


def test_signups_never_share_a_device_or_instrument_with_anyone(clock: FakeClock) -> None:
    sim = Sim(clock)
    sim.run(3600)

    owners: dict[str, set[str]] = defaultdict(set)
    for state in sim.world.states.values():
        for value in (*state.account.devices, *(i.fingerprint for i in state.account.instruments)):
            owners[value].add(state.account.account_id)

    assert len(sim.world.states) > len(sim.initial_ids)
    assert all(len(accounts) == 1 for accounts in owners.values())


def test_the_same_seed_replays_the_same_traffic(clock: FakeClock) -> None:
    first = Sim(FakeClock(), seed=5).run(300)
    second = Sim(FakeClock(), seed=5).run(300)
    other = Sim(FakeClock(), seed=6).run(300)

    assert first == second
    assert first != other


def test_the_pause_between_events_keeps_the_rate_between_two_and_five_per_second(
    clock: FakeClock,
) -> None:
    traffic = Sim(clock).traffic

    delays = [traffic.next_delay() for _ in range(2000)]

    assert min(delays) >= 1 / 5
    assert max(delays) <= 1 / 2
    assert 2 <= len(delays) / sum(delays) <= 5


@pytest.mark.anyio
async def test_running_traffic_publishes_events_and_new_accounts(clock: FakeClock) -> None:
    bus = InMemoryBus()
    sim = Sim(clock, bus=bus)
    sim.traffic.config = TrafficConfig(min_eps=2000, max_eps=5000, signup_weight=20)
    events = bus.subscribe(EVENTS, name="events")
    accounts = bus.subscribe(ACCOUNTS, name="accounts")

    task = asyncio.create_task(sim.traffic.run())
    try:
        seen = [await asyncio.wait_for(anext(events), 2) for _ in range(50)]
        new_account = await asyncio.wait_for(anext(accounts), 2)
    finally:
        task.cancel()

    assert len({e.event_id for e in seen}) == 50
    assert new_account.account_id not in sim.initial_ids


def test_logins_are_a_small_share_of_traffic_at_full_population(clock: FakeClock) -> None:
    sim = Sim(clock, size=200)
    sim.run(120)  # let the first sessions start

    events = sim.run(600)

    share = len(of_type(events, EventType.LOGIN)) / len(events)
    assert 0.03 < share < 0.25, share


def test_people_only_log_in_while_fewer_than_the_target_number_are_online(
    clock: FakeClock,
) -> None:
    sim = Sim(clock, size=200)

    def target() -> int:  # grows with the population as people sign up
        return round(sim.traffic.config.online_fraction * len(sim.world.states))

    def online() -> int:
        now = clock()
        return sum(1 for s in sim.world.states.values() if s.session and s.session.expires_at > now)

    peak = 0
    for _ in range(3000):
        clock.advance(0.3)
        event = sim.traffic.step(clock())
        if event is not None and event.type is EventType.LOGIN:
            assert online() <= target()
        peak = max(peak, online())

    assert peak >= target() * 0.8


def test_background_traffic_leaves_reserved_accounts_alone(clock: FakeClock) -> None:
    sim = Sim(clock)
    sim.run(300)
    reserved = list(sim.world.states)[:30]
    sim.world.reserve(reserved)
    # A trade opened before the reservation still settles: that is the market, not the person.
    due = {details[0] for _, _, kind, details in sim.traffic._scheduled if kind == "settle"} & set(
        reserved
    )

    events = sim.run(600)

    acted = {e.account_id for e in events if e.type is not EventType.TRADE_SETTLED}
    assert not acted & set(reserved)
    settled = {e.account_id for e in of_type(events, EventType.TRADE_SETTLED)} & set(reserved)
    assert settled == due

    sim.world.release(reserved)
    later = {e.account_id for e in sim.run(600)}
    assert later & set(reserved)


def test_a_released_account_is_logged_out(clock: FakeClock) -> None:
    sim = Sim(clock)
    sim.run(300)
    online = [s for s in sim.world.states.values() if s.session][:3]
    ids = [s.account.account_id for s in online]
    sim.world.reserve(ids)

    sim.world.release(ids)

    assert all(sim.world.states[i].session is None for i in ids)
    assert not sim.world.reserved


def test_ordinary_customers_rarely_withdraw_soon_after_depositing(clock: FakeClock) -> None:
    sim = Sim(clock, size=200)
    last_deposit: dict[str, float] = {}
    soon = withdrawals = 0

    for event in sim.run(3600):
        at = event.occurred_at.timestamp()
        if event.type is EventType.DEPOSIT_ATTEMPT and event.payload["status"] == "succeeded":
            last_deposit[event.account_id] = at
        elif event.type is EventType.WITHDRAWAL_REQUESTED:
            withdrawals += 1
            if at - last_deposit.get(event.account_id, float("-inf")) <= 60:
                soon += 1

    # Depositing and cashing out at once is what fraud looks like; ordinary people trade first.
    # A few do it anyway, so the detector meets some honest look-alikes in the background too.
    assert 0 < soon < 0.1 * withdrawals
    assert withdrawals > 150  # still an ordinary part of the traffic
