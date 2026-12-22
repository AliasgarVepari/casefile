"""Every rule's version history (docs/design.md, section 7), in the learning database.

R1 to R5 are code: a version records whether one is on, and its thresholds as they were then
(the thresholds themselves are console settings). N1, N2 and on are rules approved from
proposals, kept as definitions in the rule language. Every change is a new version, and any
version can be restored. A new rule can run in dry run first: it raises no flag, and what it
would have flagged is kept here.
"""

import asyncio
from datetime import datetime
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import JSON, Column, Integer, MetaData, String, Table, func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.detection.config import DetectionConfig
from app.detection.data_rules import ActiveRule
from app.detection.language import RuleDefinition, check_definition, describe_definition
from app.domain.flags import BUILTIN_RULES, Flag
from app.learning.changes import ChangeLog
from app.store.db import UTCDateTime

Mode = Literal["live", "dry_run", "off"]
Kind = Literal["builtin", "data"]

BUILTIN_NAMES = {
    "R1": "Low-trade cash-out",
    "R2": "Linked new accounts",
    "R3": "Mirror trading",
    "R4": "Card testing",
    "R5": "Account takeover",
}
BUILTIN_TYPOLOGY = {
    "R1": "low_trade_cashout",
    "R2": "bonus_abuse",
    "R3": "mirror_trading",
    "R4": "card_testing",
    "R5": "account_takeover",
}
DRY_RUNS_KEPT = 500


class UnknownRule(LookupError):
    pass


class RuleRefused(ValueError):
    pass


class RuleVersion(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_id: str
    kind: Kind
    version: int
    name: str
    mode: Mode
    typology: str
    # A data rule's definition, and the same in words.
    definition: RuleDefinition | None = None
    # A built-in rule's thresholds when this version was made (detection settings, unprefixed).
    thresholds: dict[str, float] = {}
    text: str
    created_at: AwareDatetime | None = None
    note: str = ""
    # The proposal it came from, when it did.
    proposal_id: str | None = None


class DryRun(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_id: str
    version: int
    flag: Flag
    recorded_at: AwareDatetime


_metadata = MetaData()
_versions = Table(
    "rule_versions",
    _metadata,
    Column("rule_id", String, primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("document", JSON, nullable=False),
)
_dry_runs = Table(
    "rule_dry_runs",
    _metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("rule_id", String, nullable=False, index=True),
    Column("version", Integer, nullable=False),
    Column("flag", JSON, nullable=False),
    Column("recorded_at", UTCDateTime, nullable=False),
)


def thresholds_of(rule_id: str, config: DetectionConfig) -> dict[str, float]:
    prefix = rule_id.lower() + "_"
    return {name: float(value) for name, value in vars(config).items() if name.startswith(prefix)}


class RuleStore:
    def __init__(self, engine: AsyncEngine, changes: ChangeLog) -> None:
        self._engine = engine
        self._changes = changes
        self._lock = asyncio.Lock()
        # The latest version of each rule, kept in memory: detection reads it on every world.
        self._current: dict[str, RuleVersion] = {}

    async def create_schema(self) -> None:
        async with self._engine.begin() as connection:
            await connection.run_sync(_metadata.create_all)

    async def load(self, config: DetectionConfig) -> None:
        """Read the latest version of every rule. R1 to R5 start at version 0: on, with the
        thresholds in force."""
        async with self._engine.connect() as connection:
            rows = (await connection.execute(select(_versions))).all()
        latest: dict[str, RuleVersion] = {}
        for row in rows:
            version = RuleVersion.model_validate(row.document)
            if version.rule_id not in latest or version.version > latest[version.rule_id].version:
                latest[version.rule_id] = version
        for rule_id in BUILTIN_RULES:
            latest.setdefault(rule_id, _builtin(rule_id, 0, "live", thresholds_of(rule_id, config)))
        self._current = latest

    # --- reading ---

    def current(self, rule_id: str) -> RuleVersion:
        found = self._current.get(rule_id)
        if found is None:
            raise UnknownRule(f"no rule {rule_id}")
        return found

    def all(self) -> list[RuleVersion]:
        return sorted(self._current.values(), key=lambda r: (r.kind != "builtin", _order(r)))

    def active(self) -> tuple[list[ActiveRule], set[str]]:
        """What detection runs: the data rules that are not off, and every rule that is."""
        running = [
            ActiveRule(r.rule_id, r.version, r.definition, r.mode)  # type: ignore[arg-type]
            for r in self.all()
            if r.kind == "data" and r.definition is not None and r.mode != "off"
        ]
        off = {r.rule_id for r in self.all() if r.mode == "off"}
        return running, off

    def titles(self) -> dict[str, str]:
        return {r.rule_id: f"{r.rule_id} {r.name}" for r in self.all()}

    def prompt_section(self, rule_id: str) -> str:
        """For the investigator: what a data rule looks for, in words. Nothing for R1 to R5,
        which the prompt already describes. A person approved every word of it."""
        found = self._current.get(rule_id)
        if found is None or found.kind != "data" or found.definition is None:
            return ""
        return (
            f"\nThe rule that raised this flag, {rule_id} {found.name}, was proposed by an AI "
            f"and approved by a person. It looks for {found.typology}: "
            f"{found.definition.description}\n{found.text}\n"
        )

    async def versions(self, rule_id: str) -> list[RuleVersion]:
        self.current(rule_id)
        async with self._engine.connect() as connection:
            rows = (
                await connection.execute(
                    select(_versions)
                    .where(_versions.c.rule_id == rule_id)
                    .order_by(_versions.c.version.desc())
                )
            ).all()
        found = [RuleVersion.model_validate(row.document) for row in rows]
        if self.current(rule_id).kind == "builtin" and all(v.version for v in found):
            found.append(_builtin(rule_id, 0, "live", thresholds_of(rule_id, DetectionConfig())))
        return found

    async def version(self, rule_id: str, version: int) -> RuleVersion:
        for found in await self.versions(rule_id):
            if found.version == version:
                return found
        raise UnknownRule(f"{rule_id} has no version {version}")

    # --- changing (each change is a new version) ---

    async def add(
        self,
        definition: RuleDefinition | dict[str, Any],
        *,
        mode: Mode,
        at: datetime,
        note: str = "",
        proposal_id: str | None = None,
    ) -> RuleVersion:
        checked = check_definition(definition)
        async with self._lock:
            numbers = [int(r[1:]) for r in self._current if r.startswith("N")]
            rule_id = f"N{max([0, *numbers]) + 1}"
            version = _data(rule_id, 1, mode, checked, at, note or "approved", proposal_id)
            await self._write(version, f"{rule_id} {checked.name}: new rule, {_mode_words(mode)}")
            return version

    async def edit(
        self,
        rule_id: str,
        definition: RuleDefinition | dict[str, Any],
        *,
        at: datetime,
        note: str = "",
        proposal_id: str | None = None,
    ) -> RuleVersion:
        checked = check_definition(definition)
        async with self._lock:
            now = self.current(rule_id)
            if now.kind != "data":
                raise RuleRefused(f"{rule_id} is code; change its thresholds in the settings")
            version = _data(
                rule_id, now.version + 1, now.mode, checked, at, note or "edited", proposal_id
            )
            await self._write(version, f"{rule_id} {checked.name}: definition changed")
            return version

    async def set_mode(
        self,
        rule_id: str,
        mode: Mode,
        *,
        at: datetime,
        note: str = "",
        proposal_id: str | None = None,
    ) -> RuleVersion:
        async with self._lock:
            now = self.current(rule_id)
            if now.kind == "builtin" and mode == "dry_run":
                raise RuleRefused(f"{rule_id} is code: it is either on or off")
            if now.mode == mode:
                return now
            version = now.model_copy(
                update={
                    "version": now.version + 1,
                    "mode": mode,
                    "created_at": at,
                    "note": note or f"{_mode_words(now.mode)} → {_mode_words(mode)}",
                    "proposal_id": proposal_id,
                }
            )
            await self._write(
                version, f"{rule_id} {now.name}: {_mode_words(now.mode)} → {_mode_words(mode)}"
            )
            return version

    async def record_thresholds(
        self,
        rule_id: str,
        thresholds: dict[str, float],
        *,
        at: datetime,
        note: str,
        proposal_id: str | None = None,
    ) -> RuleVersion:
        """A built-in rule's thresholds changed (in the settings, or by an approved proposal)."""
        async with self._lock:
            now = self.current(rule_id)
            version = now.model_copy(
                update={
                    "version": now.version + 1,
                    "thresholds": thresholds,
                    "text": _thresholds_text(thresholds),
                    "created_at": at,
                    "note": note,
                    "proposal_id": proposal_id,
                }
            )
            await self._write(version, f"{rule_id} {now.name}: {note}", log=False)
            return version

    async def restore(self, rule_id: str, version: int, *, at: datetime) -> RuleVersion:
        """Make an earlier version current again, as a new version. For R1 to R5 the caller
        applies the thresholds it returns."""
        old = await self.version(rule_id, version)
        async with self._lock:
            now = self.current(rule_id)
            restored = old.model_copy(
                update={
                    "version": now.version + 1,
                    "created_at": at,
                    "note": f"restored version {version}",
                    "proposal_id": None,
                }
            )
            await self._write(restored, f"{rule_id} {now.name}: restored version {version}")
            return restored

    # --- dry runs ---

    async def record_dry_runs(self, flags: list[Flag], *, at: datetime) -> None:
        rows = []
        for flag in flags:
            found = self._current.get(flag.rule_id)
            rows.append(
                {
                    "rule_id": flag.rule_id,
                    "version": 0 if found is None else found.version,
                    "flag": flag.model_dump(mode="json"),
                    "recorded_at": at,
                }
            )
        if not rows:
            return
        async with self._engine.begin() as connection:
            await connection.execute(_dry_runs.insert(), rows)
            for rule_id in {row["rule_id"] for row in rows}:
                keep = (
                    select(_dry_runs.c.id)
                    .where(_dry_runs.c.rule_id == rule_id)
                    .order_by(_dry_runs.c.id.desc())
                    .limit(DRY_RUNS_KEPT)
                )
                await connection.execute(
                    _dry_runs.delete().where(
                        _dry_runs.c.rule_id == rule_id, _dry_runs.c.id.not_in(keep)
                    )
                )

    async def dry_runs(self, rule_id: str, *, limit: int = 50) -> tuple[list[DryRun], int]:
        self.current(rule_id)
        async with self._engine.connect() as connection:
            rows = (
                await connection.execute(
                    select(_dry_runs)
                    .where(_dry_runs.c.rule_id == rule_id)
                    .order_by(_dry_runs.c.id.desc())
                    .limit(limit)
                )
            ).all()
            total = (
                await connection.execute(
                    select(func.count())
                    .select_from(_dry_runs)
                    .where(_dry_runs.c.rule_id == rule_id)
                )
            ).scalar_one()
        found = [
            DryRun(
                rule_id=row.rule_id,
                version=row.version,
                flag=Flag.model_validate(row.flag),
                recorded_at=row.recorded_at,
            )
            for row in rows
        ]
        return found, int(total)

    # --- inside ---

    async def _write(self, version: RuleVersion, summary: str, *, log: bool = True) -> None:
        before = self._current.get(version.rule_id)
        async with self._engine.begin() as connection:
            if before is not None and before.version == 0 and before.kind == "builtin":
                # Version 0 of a built-in rule is implied; keep it once something changes.
                await connection.execute(
                    _versions.insert()
                    .prefix_with("OR IGNORE")
                    .values(
                        rule_id=before.rule_id, version=0, document=before.model_dump(mode="json")
                    )
                )
            await connection.execute(
                _versions.insert().values(
                    rule_id=version.rule_id,
                    version=version.version,
                    document=version.model_dump(mode="json"),
                )
            )
        self._current[version.rule_id] = version
        if log:
            assert version.created_at is not None
            await self._changes.record(
                version.created_at,
                "rule",
                version.rule_id,
                summary,
                before=None if before is None else _brief(before),
                after=_brief(version),
            )


def _builtin(rule_id: str, version: int, mode: Mode, thresholds: dict[str, float]) -> RuleVersion:
    return RuleVersion(
        rule_id=rule_id,
        kind="builtin",
        version=version,
        name=BUILTIN_NAMES[rule_id],
        mode=mode,
        typology=BUILTIN_TYPOLOGY[rule_id],
        thresholds=thresholds,
        text=_thresholds_text(thresholds),
        note="as built" if version == 0 else "",
    )


def _data(
    rule_id: str,
    version: int,
    mode: Mode,
    definition: RuleDefinition,
    at: datetime,
    note: str,
    proposal_id: str | None,
) -> RuleVersion:
    return RuleVersion(
        rule_id=rule_id,
        kind="data",
        version=version,
        name=definition.name,
        mode=mode,
        typology=definition.typology,
        definition=definition,
        text=describe_definition(definition),
        created_at=at,
        note=note,
        proposal_id=proposal_id,
    )


def _thresholds_text(thresholds: dict[str, float]) -> str:
    return ", ".join(f"{name} = {value:g}" for name, value in sorted(thresholds.items()))


def _mode_words(mode: Mode) -> str:
    return {"live": "live", "dry_run": "dry run", "off": "off"}[mode]


def _order(rule: RuleVersion) -> int:
    return int(rule.rule_id[1:])


def _brief(version: RuleVersion) -> dict[str, Any]:
    return {"version": version.version, "mode": version.mode, "text": version.text}
