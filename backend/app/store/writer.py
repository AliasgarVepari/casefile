import logging

from app.bus.base import EventBus
from app.bus.topics import ACCOUNTS, EVENTS
from app.store.accounts import AccountStore
from app.store.events import EventStore

logger = logging.getLogger(__name__)


class StoreWriter:
    """Persists everything published on the bus.

    It subscribes when it is created, so nothing published afterwards is missed, and it is a
    lossless subscriber, so the simulator slows down rather than outrun the database.
    """

    def __init__(self, bus: EventBus, events: EventStore, accounts: AccountStore) -> None:
        self.events_stored = 0
        self._events = events
        self._accounts = accounts
        self._event_feed = bus.subscribe(EVENTS, name="event-store")
        self._account_feed = bus.subscribe(ACCOUNTS, name="account-store")

    async def run_events(self) -> None:
        async for event in self._event_feed:
            # One bad write must not stop the consumer: a stopped lossless consumer would
            # eventually block every publisher.
            try:
                await self._events.append([event])
            except Exception:
                logger.exception("could not store event %s", event.event_id)
            else:
                self.events_stored += 1

    async def run_accounts(self) -> None:
        async for account in self._account_feed:
            try:
                await self._accounts.upsert_many([account])
            except Exception:
                logger.exception("could not store account %s", account.account_id)
