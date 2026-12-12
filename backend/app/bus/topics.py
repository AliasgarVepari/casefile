"""The topics the pipeline publishes on."""

from app.bus.base import Topic
from app.domain.accounts import Account
from app.domain.cases import CaseFile
from app.domain.events import Event
from app.domain.flags import Flag
from app.domain.market import Tick

EVENTS: Topic[Event] = Topic("events")
TICKS: Topic[Tick] = Topic("ticks")
# New or changed account profiles, so the account store stays current.
ACCOUNTS: Topic[Account] = Topic("accounts")
# Flags raised, and flags whose status changed (superseded, closed). Always the full flag.
FLAGS: Topic[Flag] = Topic("flags")
# Case files, every time one changes (queued, investigating, finished, superseded).
CASES: Topic[CaseFile] = Topic("cases")
