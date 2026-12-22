from collections.abc import Iterable
from datetime import timedelta

from app.detection.config import DetectionConfig
from app.detection.history import History
from app.detection.rules import (
    AccountTakeover,
    Candidate,
    CardTesting,
    LinkedNewAccounts,
    LowTradeCashout,
    MirrorTrading,
)
from app.domain.accounts import Account
from app.domain.clock import Clock, utcnow
from app.domain.events import Event
from app.domain.flags import Flag
from app.domain.ids import IdGenerator


class Detector:
    """Runs every rule over each event and turns what they find into flags.

    One open flag per rule and account group: a finding that overlaps an open flag of the same
    rule is dropped, unless it is more severe. Then it replaces that flag, keeping all its
    accounts and evidence, and the old flag is marked superseded.
    """

    def __init__(
        self,
        ids: IdGenerator,
        *,
        config: DetectionConfig | None = None,
        clock: Clock = utcnow,
        profiles: Iterable[Account] = (),
    ) -> None:
        self.config = config or DetectionConfig()
        self.history = History(self.config.longest_window_s)
        self.history.know(profiles)
        self.suppressed = 0
        self._open: dict[str, Flag] = {}
        self._ids = ids
        self._clock = clock
        self._rules = (
            LowTradeCashout(),
            LinkedNewAccounts(),
            MirrorTrading(),
            CardTesting(),
            AccountTakeover(),
        )

    def reconfigure(self, config: DetectionConfig) -> None:
        """A console setting changed: thresholds apply to the next event. A longer window keeps
        more history from now on; what was already dropped stays dropped."""
        self.config = config
        self.history.keep = timedelta(seconds=config.longest_window_s)

    @property
    def open_flags(self) -> list[Flag]:
        return list(self._open.values())

    def know(self, accounts: Iterable[Account]) -> None:
        """Account profiles to compare behaviour with (home country, devices, instruments)."""
        self.history.know(accounts)

    def process(self, event: Event) -> list[Flag]:
        """Take one event. Returns every flag that is new or changed because of it."""
        self.history.add(event)
        changed: list[Flag] = []
        for rule in self._rules:
            for candidate in rule.check(event, self.history, self.config):
                changed += self._raise(candidate)
        self.history.settle(event)
        return changed

    def close(self, flag_id: str) -> Flag | None:
        """Close an open flag (after review), so the same group can be flagged again."""
        flag = self._open.pop(flag_id, None)
        return flag.model_copy(update={"status": "closed"}) if flag else None

    def _raise(self, candidate: Candidate) -> list[Flag]:
        accounts = set(candidate.account_ids)
        overlapping = [
            flag
            for flag in self._open.values()
            if flag.rule_id == candidate.rule_id and accounts & set(flag.account_ids)
        ]
        if any(flag.severity.rank >= candidate.severity.rank for flag in overlapping):
            self.suppressed += 1
            return []
        evidence = {e.event_id for e in candidate.evidence}
        for flag in overlapping:
            accounts.update(flag.account_ids)
            evidence.update(flag.triggering_event_ids)
            del self._open[flag.flag_id]
        new = Flag(
            flag_id=self._ids.new("flg"),
            rule_id=candidate.rule_id,
            account_ids=sorted(accounts),
            triggering_event_ids=sorted(evidence),
            severity=candidate.severity,
            reason=candidate.reason,
            created_at=self._clock(),
            supersedes=[flag.flag_id for flag in overlapping],
        )
        self._open[new.flag_id] = new
        return [*(f.model_copy(update={"status": "superseded"}) for f in overlapping), new]
