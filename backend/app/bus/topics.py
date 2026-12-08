"""The topics the pipeline publishes on."""

from app.bus.base import Topic
from app.domain.accounts import Account
from app.domain.events import Event
from app.domain.market import Tick

EVENTS: Topic[Event] = Topic("events")
TICKS: Topic[Tick] = Topic("ticks")
# New or changed account profiles, so the account store stays current.
ACCOUNTS: Topic[Account] = Topic("accounts")
