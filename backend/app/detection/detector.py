from collections.abc import Iterable
from datetime import datetime, timedelta

from app.detection.config import DetectionConfig
from app.detection.data_rules import ActiveRule, DataRules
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

    Beside R1 to R5 it runs the rules approved from proposals (`data_rules`). One in dry run
    raises no flag: what it would have flagged collects in `dry_runs` for the worker to record.
    Any rule can be switched off.
    """

    def __init__(
        self,
        ids: IdGenerator,
        *,
        config: DetectionConfig | None = None,
        clock: Clock = utcnow,
        profiles: Iterable[Account] = (),
        data_rules: Iterable[ActiveRule] = (),
        switched_off: Iterable[str] = (),
    ) -> None:
        self.config = config or DetectionConfig()
        self._data = DataRules(data_rules)
        self.switched_off = set(switched_off)
        self.history = History(self._keep_s())
        self.history.know(profiles)
        self.suppressed = 0
        # Would-be flags of rules in dry run, oldest first, until the worker takes them.
        self.dry_runs: list[Flag] = []
        self._dry_open: dict[str, tuple[Flag, datetime]] = {}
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
        self.history.keep = timedelta(seconds=self._keep_s())

    def set_rules(self, data_rules: Iterable[ActiveRule], switched_off: Iterable[str]) -> None:
        """The rules approved from proposals, and the rules switched off, from the next event.
        A new rule starts with no events of its own; open flags stay open."""
        self._data.set_rules(data_rules)
        self.switched_off = set(switched_off)
        self.history.keep = timedelta(seconds=self._keep_s())

    @property
    def data_rules(self) -> list[ActiveRule]:
        return list(self._data.rules)

    def _keep_s(self) -> float:
        return max(self.config.longest_window_s, self._data.longest_window_s)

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
            if rule.rule_id in self.switched_off:
                continue
            for candidate in rule.check(event, self.history, self.config):
                changed += self._raise(candidate)
        entry = self._data.add(event, self.history)
        if entry is not None:
            for active, candidate in self._data.check(entry, self.history):
                if active.rule_id in self.switched_off:
                    continue
                if active.mode == "live":
                    changed += self._raise(candidate)
                else:
                    self._dry_run(candidate, event.occurred_at)
        self.history.settle(event)
        return changed

    def take_dry_runs(self) -> list[Flag]:
        taken, self.dry_runs = self.dry_runs, []
        return taken

    def close(self, flag_id: str) -> Flag | None:
        """Close an open flag (after review), so the same group can be flagged again."""
        flag = self._open.pop(flag_id, None)
        return flag.model_copy(update={"status": "closed"}) if flag else None

    def _dry_run(self, candidate: Candidate, at: datetime) -> None:
        """Like raising a flag, kept apart. Nobody closes these, so one stops holding back
        later ones once it is older than its rule's window."""
        for flag_id, (_, seen) in list(self._dry_open.items()):
            if (at - seen).total_seconds() > max(self._data.longest_window_s, 60.0):
                del self._dry_open[flag_id]
        accounts = set(candidate.account_ids)
        overlapping = [
            flag
            for flag, _ in self._dry_open.values()
            if flag.rule_id == candidate.rule_id and accounts & set(flag.account_ids)
        ]
        if any(flag.severity.rank >= candidate.severity.rank for flag in overlapping):
            return
        for flag in overlapping:
            accounts.update(flag.account_ids)
            del self._dry_open[flag.flag_id]
        flag = Flag(
            flag_id=self._ids.new("dry"),
            rule_id=candidate.rule_id,
            account_ids=sorted(accounts),
            triggering_event_ids=sorted(e.event_id for e in candidate.evidence),
            severity=candidate.severity,
            reason=candidate.reason,
            created_at=self._clock(),
            supersedes=[flag.flag_id for flag in overlapping],
        )
        self._dry_open[flag.flag_id] = (flag, at)
        self.dry_runs.append(flag)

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
