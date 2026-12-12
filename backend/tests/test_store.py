from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.domain.accounts import Account, BehaviourProfile, PaymentInstrument
from app.domain.events import DepositAttempt, Event, EventType, Login, new_event
from app.domain.ids import IdGenerator
from app.store import AccountStore, Database, EventStore
from tests.helpers import FakeClock

pytestmark = pytest.mark.anyio

# A fixed non-UTC offset, independent of the machine's own timezone.
PLUS_FIVE_THIRTY = timezone(timedelta(hours=5, minutes=30))


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[Database]:
    database = Database(tmp_path / "test.db")
    await database.create_schema()
    yield database
    await database.dispose()


@pytest.fixture
def ids(clock: FakeClock) -> IdGenerator:
    return IdGenerator(clock)


def login(ids: IdGenerator, clock: FakeClock, account_id: str = "acc_000001") -> Event:
    clock.advance(1)
    payload = Login(device_fp="dev_fp_8f2a11", ip="10.1.2.3", country="GB")
    return new_event(ids, account_id, clock(), payload)


def deposit(ids: IdGenerator, clock: FakeClock, account_id: str = "acc_000001") -> Event:
    clock.advance(1)
    payload = DepositAttempt(
        amount=50, method="card", instrument_fp="card_fp_8f2a11", status="succeeded"
    )
    return new_event(ids, account_id, clock(), payload)


def account(account_id: str = "acc_000001", name: str = "Zib Fizzlewick") -> Account:
    return Account(
        account_id=account_id,
        display_name=name,
        country="GB",
        signed_up_at=datetime(2025, 6, 1, tzinfo=UTC),
        home_ip="10.1.2.3",
        devices=("dev_fp_8f2a11",),
        instruments=(PaymentInstrument(fingerprint="card_fp_8f2a11", method="card"),),
        profile=BehaviourProfile.CASUAL,
    )


async def test_stored_events_come_back_unchanged(
    db: Database, ids: IdGenerator, clock: FakeClock
) -> None:
    store = EventStore(db)
    events = [login(ids, clock), deposit(ids, clock)]

    await store.append(events)

    assert await store.get_many([e.event_id for e in events]) == events
    assert await store.count() == 2


async def test_get_many_skips_unknown_ids_and_returns_oldest_first(
    db: Database, ids: IdGenerator, clock: FakeClock
) -> None:
    store = EventStore(db)
    first, second = login(ids, clock), deposit(ids, clock)
    await store.append([first, second])

    found = await store.get_many([second.event_id, "evt_does_not_exist", first.event_id])

    assert found == [first, second]


async def test_appending_an_event_twice_stores_it_once(
    db: Database, ids: IdGenerator, clock: FakeClock
) -> None:
    store = EventStore(db)
    event = login(ids, clock)

    await store.append([event])
    await store.append([event])

    assert await store.count() == 1


async def test_query_filters_by_account_and_type(
    db: Database, ids: IdGenerator, clock: FakeClock
) -> None:
    store = EventStore(db)
    mine = [login(ids, clock), deposit(ids, clock), login(ids, clock)]
    theirs = [login(ids, clock, "acc_000002")]
    await store.append(mine + theirs)

    assert await store.query(account_id="acc_000001") == mine
    assert await store.query(account_id="acc_000001", types=[EventType.DEPOSIT_ATTEMPT]) == [
        mine[1]
    ]
    assert await store.query(types=[EventType.LOGIN]) == [mine[0], mine[2], theirs[0]]


async def test_query_window_includes_since_and_excludes_until(
    db: Database, ids: IdGenerator, clock: FakeClock
) -> None:
    store = EventStore(db)
    events = [login(ids, clock) for _ in range(4)]
    await store.append(events)

    found = await store.query(since=events[1].occurred_at, until=events[3].occurred_at)

    assert found == events[1:3]


async def test_query_limit_keeps_the_most_recent_events_oldest_first(
    db: Database, ids: IdGenerator, clock: FakeClock
) -> None:
    store = EventStore(db)
    events = [login(ids, clock) for _ in range(5)]
    await store.append(events)

    assert await store.query(limit=2) == events[3:]


async def test_events_in_other_timezones_are_stored_as_the_same_instant(
    db: Database, ids: IdGenerator, clock: FakeClock
) -> None:
    store = EventStore(db)
    event = login(ids, clock)
    shifted = event.model_copy(
        update={"occurred_at": event.occurred_at.astimezone(PLUS_FIVE_THIRTY)}
    )

    await store.append([shifted])

    (stored,) = await store.get_many([event.event_id])
    assert stored.occurred_at == event.occurred_at
    assert stored.occurred_at.utcoffset() == timedelta(0)


async def test_events_can_be_found_by_a_payload_value(
    db: Database, ids: IdGenerator, clock: FakeClock
) -> None:
    store = EventStore(db)
    mine = login(ids, clock)  # device dev_fp_8f2a11
    theirs = login(ids, clock, "acc_000002")
    card = deposit(ids, clock, "acc_000003")  # instrument card_fp_8f2a11
    await store.append([mine, theirs, card])

    by_device = await store.with_values(
        ["device_fp"], ["dev_fp_8f2a11"], exclude_account="acc_000001"
    )
    by_either = await store.with_values(
        ["device_fp", "instrument_fp"], ["dev_fp_8f2a11", "card_fp_8f2a11"]
    )

    assert by_device == [theirs]
    assert by_either == [mine, theirs, card]
    assert await store.with_values(["ip"], []) == []


async def test_accounts_are_saved_replaced_and_counted(db: Database) -> None:
    store = AccountStore(db)

    await store.upsert_many([account(), account("acc_000002")])
    await store.upsert_many([account(name="Quill Snorkelby")])

    assert await store.count() == 2
    assert await store.get("acc_000001") == account(name="Quill Snorkelby")
    assert await store.get("acc_000002") == account("acc_000002")
    assert await store.get("acc_999999") is None


async def test_a_fresh_schema_starts_empty(
    tmp_path: Path, ids: IdGenerator, clock: FakeClock
) -> None:
    path = tmp_path / "world.db"
    old = Database(path)
    await old.create_schema()
    await EventStore(old).append([login(ids, clock)])
    await old.dispose()

    new = Database(path)
    await new.create_schema(fresh=True)

    assert await EventStore(new).count() == 0
    await new.dispose()
