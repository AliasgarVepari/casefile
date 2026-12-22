"""Settings a person can change in the console (docs/design.md, section 8).

Each one starts at its environment value (or the code's default) and can be overridden. An
override is kept in the learning database, so it outlives worlds and restarts on the same
disk; it is applied to the running world at once and to every world built after it. Every
change goes to the change log with the value before.
"""

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel
from sqlalchemy import JSON, Column, MetaData, String, Table, select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import Settings
from app.detection.config import DetectionConfig
from app.learning.changes import ChangeLog
from app.learning.memory import MemoryLookup
from app.store.db import UTCDateTime

if TYPE_CHECKING:
    from app.console.console import Console
    from app.runtime import Runtime

Kind = Literal["int", "float"]
Apply = Callable[["Runtime | None", "Console", float], None]


class UnknownSetting(LookupError):
    pass


class BadValue(ValueError):
    pass


@dataclass(frozen=True)
class SettingSpec:
    name: str
    label: str
    description: str
    group: str
    kind: Kind
    minimum: float
    maximum: float
    # "settings": a field of Settings; "detection": a field of DetectionConfig.
    source: Literal["settings", "detection"]
    apply: Apply


class SettingView(BaseModel):
    name: str
    label: str
    description: str
    group: str
    kind: Kind
    minimum: float
    maximum: float
    value: float
    # The value without the console: the environment's, or the code's default.
    default: float
    overridden: bool


def _budget(runtime: "Runtime | None", _console: "Console", value: float) -> None:
    if runtime is not None:
        runtime.budget.limit = int(value)


def _spare(runtime: "Runtime | None", _console: "Console", value: float) -> None:
    if runtime is not None:
        runtime.agents.spare_share = value


def _director(field: str) -> Apply:
    def apply(runtime: "Runtime | None", _console: "Console", value: float) -> None:
        if runtime is not None:
            runtime.director.reconfigure(
                **{field: int(value) if field != "random_per_hour" else value}
            )

    return apply


def _memory(field: str) -> Apply:
    def apply(runtime: "Runtime | None", _console: "Console", value: float) -> None:
        lookup: MemoryLookup | None = None if runtime is None else runtime.memory_lookup
        if lookup is not None:
            lookup.config = dataclasses.replace(lookup.config, **{field: int(value)})

    return apply


def _playbook_size(_runtime: "Runtime | None", console: "Console", value: float) -> None:
    console.playbooks.max_tokens = int(value)


def _drafts_per_day(_runtime: "Runtime | None", console: "Console", value: float) -> None:
    console.draft_budget.limit = int(value)


def _collected_cap(_runtime: "Runtime | None", console: "Console", value: float) -> None:
    console.collected.max_events = int(value)


def _rounds_per_day(_runtime: "Runtime | None", console: "Console", value: float) -> None:
    console.proposal_budget.limit = int(value)


def _detection(runtime: "Runtime | None", console: "Console", _value: float) -> None:
    if runtime is not None:
        runtime.detection.detector.reconfigure(console.detection_config())


_INVESTIGATIONS = "Investigations"
_SCENARIOS = "Scenarios"
_MEMORY = "Memory"
_PLAYBOOKS = "Playbooks"
_DETECTION = "Detection rules"
_PROPOSALS = "Rule proposals"

_GENERAL = (
    SettingSpec(
        "daily_investigation_budget",
        "Live investigations a day",
        "On the site's own model key. Replay mode after that. Lesson drafts count too.",
        _INVESTIGATIONS, "int", 0, 10_000, "settings", _budget,
    ),
    SettingSpec(
        "spare_budget_share",
        "Spare budget share for low flags",
        "Low flags are investigated by themselves while more than this share of the day's "
        "budget is left; otherwise they wait for someone to ask.",
        _INVESTIGATIONS, "float", 0, 1, "settings", _spare,
    ),
    SettingSpec(
        "scenario_random_per_hour",
        "Random scenarios an hour",
        "Scenarios that start by themselves, on average.",
        _SCENARIOS, "float", 0, 120, "settings", _director("random_per_hour"),
    ),
    SettingSpec(
        "scenario_max_active",
        "Scenarios at once",
        "Running at the same time; injections beyond this are refused.",
        _SCENARIOS, "int", 1, 20, "settings", _director("max_active"),
    ),
    SettingSpec(
        "scenario_level_after",
        "Scenarios before the next level",
        "The run moves up a level after this many scenarios at the current one. 0: never.",
        _SCENARIOS, "int", 0, 1_000, "settings", _director("level_after"),
    ),
    SettingSpec(
        "memory_top_k",
        "Past cases shown",
        "How many of the most similar past cases the memory tool returns.",
        _MEMORY, "int", 1, 20, "settings", _memory("top_k"),
    ),
    SettingSpec(
        "memory_count_k",
        "Past cases counted",
        "Among how many of the closest past cases the decisions are counted.",
        _MEMORY, "int", 1, 200, "settings", _memory("count_k"),
    ),
    SettingSpec(
        "playbook_max_tokens",
        "Playbook size limit (tokens)",
        "Per playbook, counting switched-on lessons. Bounds what each case costs.",
        _PLAYBOOKS, "int", 100, 4_000, "settings", _playbook_size,
    ),
    SettingSpec(
        "lesson_drafts_per_day",
        "AI lesson drafts a day",
        "Drafts written by the model after a rejection. Each also uses one live investigation.",
        _PLAYBOOKS, "int", 0, 1_000, "settings", _drafts_per_day,
    ),
    SettingSpec(
        "collected_max_events",
        "Events kept for backtests",
        "Collected events that proposals read and backtests replay; the oldest go first.",
        _PROPOSALS, "int", 10_000, 2_000_000, "settings", _collected_cap,
    ),
    SettingSpec(
        "proposal_rounds_per_day",
        "AI proposal rounds a day",
        "Rounds of rule proposals the model may run. Each also uses one live investigation.",
        _PROPOSALS, "int", 0, 100, "settings", _rounds_per_day,
    ),
)  # fmt: skip

_DETECTION_HELP = {
    "r1_window_s": ("R1 window (s)", "Deposits counted before a withdrawal."),
    "r1_min_withdrawal_share": ("R1 withdrawal share", "Of the deposits, to count as a cash-out."),
    "r1_max_turnover": ("R1 most turnover", "Stakes over deposits below which R1 fires."),
    "r1_low_turnover": ("R1 almost no trading", "Turnover below this is the full pattern (high)."),
    "r2_window_s": ("R2 window (s)", "Accounts sharing a device, address or instrument within it."),
    "r2_min_accounts": ("R2 linked accounts", "Accounts sharing something, one of them new."),
    "r2_ring_size": ("R2 ring size", "Linked accounts that all took a bonus: the full pattern."),
    "r3_pair_gap_s": ("R3 pair gap (s)", "Opposite trades at most this far apart."),
    "r3_window_s": ("R3 window (s)", "Mirrored pairs counted within it."),
    "r3_min_pairs": ("R3 pairs", "Mirrored pairs needed."),
    "r4_window_s": ("R4 window (s)", "Failed deposits counted before a success."),
    "r4_min_failures": ("R4 failures", "Failed deposits before a success."),
    "r4_distinct_instruments": ("R4 instruments", "Different instruments: the full pattern."),
    "r5_window_s": ("R5 window (s)", "A withdrawal within it after an unfamiliar login."),
}  # fmt: skip


def _detection_spec(field: dataclasses.Field[Any]) -> SettingSpec:
    label, description = _DETECTION_HELP[field.name]
    is_int = field.type in (int, "int")
    if field.name.endswith("_s"):
        low, high = 1.0, 3_600.0
    elif field.name in ("r1_min_withdrawal_share", "r1_low_turnover"):
        low, high = 0.0, 1.0
    elif field.name == "r1_max_turnover":
        low, high = 0.0, 20.0
    else:
        low, high = 1.0, 50.0
    return SettingSpec(
        f"detection.{field.name}",
        label,
        description,
        _DETECTION,
        "int" if is_int else "float",
        low,
        high,
        "detection",
        _detection,
    )


SPECS: dict[str, SettingSpec] = {
    spec.name: spec
    for spec in (*_GENERAL, *(_detection_spec(f) for f in dataclasses.fields(DetectionConfig)))
}

_metadata = MetaData()
_settings = Table(
    "console_settings",
    _metadata,
    Column("name", String, primary_key=True),
    Column("value", JSON, nullable=False),
    Column("updated_at", UTCDateTime, nullable=False),
)


class SettingsStore:
    def __init__(self, engine: AsyncEngine, changes: ChangeLog, base: Settings) -> None:
        self._engine = engine
        self._changes = changes
        self._base = base
        self._values: dict[str, float] = {}

    async def create_schema(self) -> None:
        async with self._engine.begin() as connection:
            await connection.run_sync(_metadata.create_all)

    async def load(self) -> None:
        async with self._engine.connect() as connection:
            rows = (await connection.execute(select(_settings))).all()
        # A setting that no longer exists, or whose range moved, is ignored.
        self._values = {
            row.name: float(row.value)
            for row in rows
            if row.name in SPECS and _fits(SPECS[row.name], float(row.value))
        }

    def default(self, name: str) -> float:
        spec = _spec(name)
        if spec.source == "detection":
            return float(getattr(DetectionConfig(), name.removeprefix("detection.")))
        return float(getattr(self._base, name))

    def value(self, name: str) -> float:
        return self._values.get(name, self.default(name))

    def overrides(self, source: Literal["settings", "detection"]) -> dict[str, Any]:
        found: dict[str, Any] = {}
        for name, value in self._values.items():
            spec = SPECS[name]
            if spec.source == source:
                key = name.removeprefix("detection.")
                found[key] = int(value) if spec.kind == "int" else value
        return found

    def views(self) -> list[SettingView]:
        return [self.view(name) for name in SPECS]

    def view(self, name: str) -> SettingView:
        spec = _spec(name)
        return SettingView(
            name=name,
            label=spec.label,
            description=spec.description,
            group=spec.group,
            kind=spec.kind,
            minimum=spec.minimum,
            maximum=spec.maximum,
            value=self.value(name),
            default=self.default(name),
            overridden=name in self._values,
        )

    async def set(self, name: str, value: float, *, at: datetime) -> SettingView:
        spec = _spec(name)
        if spec.kind == "int" and value != int(value):
            raise BadValue(f"{spec.label} must be a whole number")
        if not _fits(spec, value):
            raise BadValue(f"{spec.label} must be from {spec.minimum:g} to {spec.maximum:g}")
        before = self.value(name)
        async with self._engine.begin() as connection:
            await connection.execute(_settings.delete().where(_settings.c.name == name))
            await connection.execute(
                _settings.insert().values(name=name, value=value, updated_at=at)
            )
        self._values[name] = float(value)
        await self._changes.record(
            at, "setting", name, f"{spec.label}: {before:g} → {value:g}", before=before, after=value
        )
        return self.view(name)

    async def reset(self, name: str, *, at: datetime) -> SettingView:
        spec = _spec(name)
        if name not in self._values:
            return self.view(name)
        before = self._values.pop(name)
        async with self._engine.begin() as connection:
            await connection.execute(_settings.delete().where(_settings.c.name == name))
        after = self.default(name)
        await self._changes.record(
            at,
            "setting",
            name,
            f"{spec.label}: {before:g} → {after:g} (back to the default)",
            before=before,
            after=after,
        )
        return self.view(name)


def _spec(name: str) -> SettingSpec:
    spec = SPECS.get(name)
    if spec is None:
        raise UnknownSetting(f"no setting {name}")
    return spec


def _fits(spec: SettingSpec, value: float) -> bool:
    return spec.minimum <= value <= spec.maximum
