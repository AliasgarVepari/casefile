"""Who investigates a case: a replay of a recorded run, or the live model.

Owner's decisions (12 Dec 2026):
- A flag that matches a recorded investigation is replayed: that is free and labelled
  "recorded run". In replay mode the scenarios themselves are recordings, so their flags match.
- Otherwise the live model investigates, while the day's budget lasts (50 live investigations a
  day, `DAILY_INVESTIGATION_BUDGET`) and the provider is not refusing. After a refusal (HTTP 429)
  live investigations pause for a while and new scenarios are played from recordings.
- High and medium flags are investigated on arrival. Low flags wait for a visitor, unless a
  recording fits them or more than `spare_share` of the day's budget is left.

The budget belongs to the app, so a world reset does not refill it. It counts days in UTC.

Owner's decision (13 Dec 2026): a visitor can lend the site their own key
(`app.cases.visitor_keys`). While one is connected the site is live: such a key is used before
the site's own and outside the daily budget, since it is the visitor's money. It pays for high
and medium flags as they arrive and for any case a visitor asks for, never for a low flag
nobody asked about. A flag with a recording is still replayed, which costs nobody anything.
"""

from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Literal

from app.agent.llm.base import LLMClient
from app.agent.llm.replay import ReplayLLM
from app.agent.loop import Investigator
from app.agent.prompts import flag_facts
from app.cases.visitor_keys import VisitorKeys
from app.domain.clock import Clock, utcnow
from app.domain.flags import Flag, Severity

AgentMode = Literal["live", "recorded", "scripted", "off"]
AUTO = frozenset({Severity.HIGH, Severity.MEDIUM})


class DailyBudget:
    """Live investigations allowed per UTC day."""

    def __init__(self, limit: int, *, clock: Clock = utcnow) -> None:
        self.limit = limit
        self._clock = clock
        self._day: date | None = None
        self._used = 0

    def _today(self) -> None:
        today = self._clock().date()
        if today != self._day:
            self._day, self._used = today, 0

    @property
    def used(self) -> int:
        self._today()
        return self._used

    def remaining(self) -> int:
        self._today()
        return max(0, self.limit - self._used)

    def take(self) -> bool:
        """Use one live investigation, if any is left today."""
        if self.remaining() <= 0:
            return False
        self._used += 1
        return True


class Agents:
    def __init__(
        self,
        live: Investigator | None,
        replay: Investigator | None,
        budget: DailyBudget,
        *,
        pause_s: float = 600.0,
        spare_share: float = 0.5,
        clock: Clock = utcnow,
        visitors: VisitorKeys | None = None,
        lend: Callable[[LLMClient], Investigator] | None = None,
    ) -> None:
        """`visitors` holds the keys visitors lend; `lend` builds this world's investigator
        around a model client on one of them."""
        self.live = live
        self.replay = replay
        self.budget = budget
        self.visitors = visitors
        self._lend = lend
        self._pause = timedelta(seconds=pause_s)
        # A console setting: may change while the world runs.
        self.spare_share = spare_share
        self._clock = clock
        self._paused_until: datetime | None = None

    @classmethod
    def only(cls, investigator: Investigator | None) -> "Agents":
        """One investigator, no daily limit, and low flags left for a visitor."""
        return cls(investigator, None, DailyBudget(10**9), spare_share=1.0)

    @property
    def any(self) -> bool:
        return self.live is not None or self.replay is not None or self._lending

    @property
    def _lending(self) -> bool:
        """Whether visitors can lend keys here at all."""
        return self.visitors is not None and self.visitors.enabled and self._lend is not None

    def on_a_visitors_key(self) -> bool:
        """Whether the next live investigation would be paid for by a visitor's key."""
        return self._lending and self.visitors is not None and self.visitors.ready()

    def live_ready(self) -> bool:
        return self.why_not_live() is None

    def why_not_live(self) -> str | None:
        """Why the live model cannot take a case now, in words for the page."""
        if self.on_a_visitors_key():
            return None
        if self.live is None:
            return "no model key is configured"
        if self._paused_until is not None and self._clock() < self._paused_until:
            return "the model provider refused a request; live runs resume shortly"
        if self.budget.remaining() <= 0:
            return "today's budget of live investigations is spent"
        return None

    def pause(self) -> None:
        """The provider refused (HTTP 429): no live investigations for a while."""
        self._paused_until = self._clock() + self._pause

    @property
    def mode(self) -> AgentMode:
        if self.on_a_visitors_key():
            assert self.visitors is not None
            return self.visitors.mode
        if self.live is not None and self.live_ready():
            return self.live.llm.mode
        return "recorded" if self.replay is not None else "off"

    @property
    def model(self) -> str | None:
        if self.on_a_visitors_key():
            assert self.visitors is not None
            return self.visitors.model
        chosen = self.live if self.live is not None and self.live_ready() else self.replay
        return None if chosen is None else chosen.llm.model

    def recorded(self, flag: Flag) -> bool:
        if self.replay is None or not isinstance(self.replay.llm, ReplayLLM):
            return False
        return self.replay.llm.find(flag_facts(flag)) is not None

    def can_investigate(self, flag: Flag) -> bool:
        return self.recorded(flag) or self.live_ready()

    def automatic(self, flag: Flag) -> bool:
        """Whether a new flag is investigated without anyone asking."""
        if self.recorded(flag):
            return True
        if not self.live_ready():
            return False
        if flag.severity in AUTO:
            return True
        if self.on_a_visitors_key():
            return False  # a visitor's money: only for what somebody asked for
        return self.budget.remaining() > self.spare_share * self.budget.limit

    def choose(self, flag: Flag) -> Investigator | None:
        """The investigator for this case, using up one live investigation if it is live."""
        if self.recorded(flag):
            return self.replay
        return self.take_live()

    def take_live(self) -> Investigator | None:
        if self.on_a_visitors_key():
            assert self.visitors is not None and self._lend is not None
            lent = self.visitors.take()
            if lent is not None:
                return self._lend(lent)
        if self.live is None or not self.live_ready() or not self.budget.take():
            return None
        return self.live
