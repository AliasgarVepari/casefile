"""What the console works on, kept for the life of the app (every world shares it): playbooks,
lesson drafts, settings, rules, collected data, rule proposals and the change log, all in the
learning database."""

import asyncio
import dataclasses
import logging
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from app.agent.llm.base import LLMClient
from app.cases.agents import Agents, DailyBudget
from app.config import Settings
from app.console.settings import SPECS, SettingsStore, SettingView
from app.detection.config import DetectionConfig
from app.detection.language import RuleDefinition, check_definition
from app.domain.clock import Clock, utcnow
from app.domain.flags import BUILTIN_RULES, Flag
from app.learning.backtest import Backtester, BacktestResult, Setup
from app.learning.changes import ChangeLog
from app.learning.collected import CollectedData
from app.learning.db import learning_engine
from app.learning.drafts import DraftStore
from app.learning.playbooks import PlaybookStore
from app.learning.proposals import (
    Cause,
    Change,
    ChangeDecided,
    Proposal,
    ProposalStore,
    RoundContext,
    describe_change,
    run_round,
)
from app.learning.rules import Mode, RuleRefused, RuleStore, RuleVersion, thresholds_of

if TYPE_CHECKING:
    from app.runtime import Runtime

logger = logging.getLogger(__name__)


class Console:
    def __init__(self, settings: Settings, *, clock: Clock = utcnow) -> None:
        self.base = settings
        self.clock = clock
        self._engine = learning_engine(settings.learning_path)
        self.changes = ChangeLog(self._engine)
        self.playbooks = PlaybookStore(
            self._engine, self.changes, max_tokens=settings.playbook_max_tokens
        )
        self.drafts = DraftStore(self._engine, self.changes)
        self.settings = SettingsStore(self._engine, self.changes, settings)
        self.draft_budget = DailyBudget(settings.lesson_drafts_per_day, clock=clock)
        self.rules = RuleStore(self._engine, self.changes)
        self.collected = CollectedData(self._engine, max_events=settings.collected_max_events)
        self.backtester = Backtester(self.collected)
        self.proposals = ProposalStore(self._engine, self.changes)
        self.proposal_budget = DailyBudget(settings.proposal_rounds_per_day, clock=clock)
        self._round: asyncio.Task[Proposal] | None = None
        self.last_round_problem: str | None = None

    async def open(self) -> None:
        stores = (
            self.changes,
            self.playbooks,
            self.drafts,
            self.settings,
            self.rules,
            self.collected,
            self.proposals,
        )
        for store in stores:
            await store.create_schema()
        await self.settings.load()
        for name in (
            "playbook_max_tokens",
            "lesson_drafts_per_day",
            "collected_max_events",
            "proposal_rounds_per_day",
        ):
            SPECS[name].apply(None, self, self.settings.value(name))
        await self.rules.load(self.detection_config())
        for rule in self.rules.all():
            if rule.kind == "data":
                self.playbooks.register(rule.rule_id, f"{rule.rule_id} {rule.name}")

    async def close(self) -> None:
        if self._round is not None and not self._round.done():
            self._round.cancel()
        await self._engine.dispose()

    # --- for building a world ---

    def world_settings(self) -> Settings:
        """The app's settings with the console's overrides."""
        return self.base.model_copy(update=self.settings.overrides("settings"))

    def detection_config(self) -> DetectionConfig:
        return dataclasses.replace(DetectionConfig(), **self.settings.overrides("detection"))

    def setup(self) -> Setup:
        """What detection runs now: thresholds, rules approved from proposals, rules off."""
        running, off = self.rules.active()
        return Setup(self.detection_config(), tuple(running), frozenset(off))

    def apply_rules(self, runtime: "Runtime | None") -> None:
        if runtime is not None:
            running, off = self.rules.active()
            runtime.detection.detector.set_rules(running, off)

    async def record_dry_runs(self, flags: list[Flag]) -> None:
        await self.rules.record_dry_runs(flags, at=self.now())

    def take_draft_model(self, agents: Agents) -> tuple[LLMClient | None, str | None]:
        """The model for one lesson draft, using up a draft and a live investigation."""
        return self._take_model(agents, self.draft_budget, "today's AI lesson drafts are used up")

    def take_proposal_model(self, agents: Agents) -> tuple[LLMClient | None, str | None]:
        """The model for one round of proposals, using up a round and a live investigation."""
        return self._take_model(
            agents, self.proposal_budget, "today's rounds of rule proposals are used up"
        )

    def _take_model(
        self, agents: Agents, budget: DailyBudget, spent: str
    ) -> tuple[LLMClient | None, str | None]:
        if budget.remaining() <= 0:
            return None, spent
        investigator = agents.take_live()
        if investigator is None:
            return None, agents.why_not_live() or "the live model is not available"
        budget.take()
        return investigator.llm, None

    # --- settings ---

    async def set(self, name: str, value: float, runtime: "Runtime | None") -> SettingView:
        before = self.detection_config()
        view = await self.settings.set(name, value, at=self.now())
        SPECS[name].apply(runtime, self, view.value)
        await self._threshold_changed(name, before, note=f"{view.label} → {view.value:g}")
        return view

    async def reset(self, name: str, runtime: "Runtime | None") -> SettingView:
        before = self.detection_config()
        view = await self.settings.reset(name, at=self.now())
        SPECS[name].apply(runtime, self, view.value)
        await self._threshold_changed(name, before, note=f"{view.label} back to the default")
        return view

    async def _threshold_changed(
        self, name: str, before: DetectionConfig, *, note: str, proposal_id: str | None = None
    ) -> None:
        """A built-in rule's thresholds are part of its version history."""
        field = name.removeprefix("detection.")
        rule_id = field[:2].upper()
        if not name.startswith("detection.") or rule_id not in BUILTIN_RULES:
            return
        after = thresholds_of(rule_id, self.detection_config())
        if after != thresholds_of(rule_id, before):
            await self.rules.record_thresholds(
                rule_id, after, at=self.now(), note=note, proposal_id=proposal_id
            )

    # --- rules ---

    async def set_rule_mode(
        self, rule_id: str, mode: Mode, runtime: "Runtime | None"
    ) -> RuleVersion:
        version = await self.rules.set_mode(rule_id, mode, at=self.now())
        self.apply_rules(runtime)
        return version

    async def edit_rule(
        self, rule_id: str, definition: object, runtime: "Runtime | None"
    ) -> RuleVersion:
        version = await self.rules.edit(rule_id, check_definition(definition), at=self.now())
        self.apply_rules(runtime)
        return version

    async def restore_rule(
        self, rule_id: str, version: int, runtime: "Runtime | None"
    ) -> RuleVersion:
        restored = await self.rules.restore(rule_id, version, at=self.now())
        if restored.kind == "builtin":
            # The thresholds are settings: put back each one that differs, without making
            # more versions than the one just restored.
            now = self.detection_config()
            for field, value in restored.thresholds.items():
                if float(getattr(now, field)) != value:
                    name = f"detection.{field}"
                    view = await self.settings.set(name, value, at=self.now())
                    SPECS[name].apply(runtime, self, view.value)
        self.apply_rules(runtime)
        return restored

    async def backtest(
        self,
        kind: Literal["new_rule", "edit_rule", "threshold", "switch_off"],
        *,
        rule_id: str | None = None,
        definition: object = None,
        setting: str | None = None,
        value: float | None = None,
    ) -> BacktestResult:
        """For the console: backtest a change before approving it, edited or not."""
        now = self.setup()
        if kind in ("new_rule", "edit_rule"):
            checked = check_definition(definition)
            if kind == "new_rule":
                return await self.backtester.new_rule(checked, now)
            return await self.backtester.edit_rule(self._data_rule(rule_id), checked, now)
        rule = self.rules.current(rule_id or "")
        if kind == "switch_off":
            return await self.backtester.switch_off(rule.rule_id, now)
        field = (setting or "").removeprefix("detection.")
        if rule.kind != "builtin" or not field.startswith(rule.rule_id.lower() + "_"):
            raise RuleRefused(f"{rule.rule_id} has no threshold {setting}")
        if value is None:
            raise RuleRefused("value: a number")
        self._in_range(field, value)
        return await self.backtester.threshold(rule.rule_id, {field: value}, now)

    def _data_rule(self, rule_id: str | None) -> str:
        rule = self.rules.current(rule_id or "")
        if rule.kind != "data":
            raise RuleRefused(f"{rule.rule_id} is code; change its thresholds instead")
        return rule.rule_id

    def _in_range(self, field: str, value: float) -> None:
        spec = SPECS[f"detection.{field}"]
        if not spec.minimum <= value <= spec.maximum:
            raise RuleRefused(f"{spec.label} must be from {spec.minimum:g} to {spec.maximum:g}")
        if spec.kind == "int" and value != int(value):
            raise RuleRefused(f"{spec.label} must be a whole number")

    def threshold_range(self, field: str) -> tuple[float, float] | None:
        spec = SPECS.get(f"detection.{field}")
        return None if spec is None else (spec.minimum, spec.maximum)

    # --- rule proposals ---

    @property
    def round_running(self) -> bool:
        return self._round is not None and not self._round.done()

    async def run_round(self, cause: Cause, runtime: "Runtime | None") -> Proposal:
        """One round of rule proposals, now (the caller waits for it)."""
        totals = await self.collected.totals()

        async def gather() -> RoundContext:
            memory = []
            if runtime is not None and runtime.memory is not None:
                memory = await runtime.memory.all()
            return RoundContext(
                collected=self.collected,
                backtester=self.backtester,
                rules=self.rules,
                setup=self.setup(),
                memory=memory,
                waiting=await self.proposals.waiting(),
                threshold_range=self.threshold_range,
            )

        def take() -> tuple[LLMClient | None, str | None]:
            if runtime is None:
                return None, "no world is running"
            return self.take_proposal_model(runtime.agents)

        proposal = await run_round(
            cause, take, gather, self.proposals, clock=self.clock, totals=totals
        )
        self.last_round_problem = proposal.problem
        merged = f", merging {len(proposal.merged_from)}" if proposal.merged_from else ""
        outcome = (
            proposal.problem
            or f"{len(proposal.open_changes)} change(s) waiting for a person{merged}"
        )
        await self.changes.record(
            self.now(),
            "rule",
            proposal.proposal_id,
            f"rule proposal round ({cause}): {outcome}",
        )
        return proposal

    def start_round(self, cause: Cause, runtime: "Runtime | None") -> bool:
        """Start a round in the background. False when one is already running."""
        if self.round_running:
            return False

        async def go() -> Proposal:
            try:
                return await self.run_round(cause, runtime)
            except Exception as error:
                logger.exception("the round of rule proposals failed")
                self.last_round_problem = f"the round failed: {error}"
                raise

        self._round = asyncio.create_task(go(), name="rule-proposals-round")
        return True

    async def approve_change(
        self,
        proposal_id: str,
        change_id: str,
        runtime: "Runtime | None",
        *,
        definition: object = None,
        value: float | None = None,
        mode: Mode = "dry_run",
        note: str | None = None,
    ) -> tuple[Proposal, Change]:
        """Make one change real: a person approved it, as proposed or edited."""
        async with self.proposals.lock_changes:
            proposal, change = await self._open_change(proposal_id, change_id)
            at = self.now()
            edited = False
            if change.kind == "new_rule":
                final = self._edited_definition(change.definition, definition)
                edited = final != change.definition
                if mode not in ("live", "dry_run"):
                    raise RuleRefused("mode: a new rule starts live or in dry run")
                rule = await self.rules.add(
                    final, mode=mode, at=at, note=note or "", proposal_id=proposal_id
                )
                self.playbooks.register(rule.rule_id, f"{rule.rule_id} {rule.name}")
                applied = f"added {rule.rule_id}, {'dry run' if mode == 'dry_run' else 'live'}"
                update = {"rule_id": rule.rule_id, "definition": final}
            elif change.kind == "edit_rule":
                assert change.rule_id is not None
                final = self._edited_definition(change.definition, definition)
                edited = final != change.definition
                rule = await self.rules.edit(
                    change.rule_id, final, at=at, note=note or "", proposal_id=proposal_id
                )
                applied = f"{rule.rule_id} version {rule.version}"
                update = {"definition": final}
            elif change.kind == "threshold":
                assert change.setting is not None and change.value is not None
                final_value = change.value if value is None else float(value)
                edited = final_value != change.value
                self._in_range(change.setting, final_value)
                before = self.detection_config()
                name = f"detection.{change.setting}"
                view = await self.settings.set(name, final_value, at=at)
                SPECS[name].apply(runtime, self, view.value)
                await self._threshold_changed(
                    name,
                    before,
                    note=f"{change.setting} → {final_value:g} (proposal {proposal_id})",
                    proposal_id=proposal_id,
                )
                applied = f"{change.setting} set to {final_value:g}"
                update = {"value": final_value}
            else:
                assert change.rule_id is not None
                await self.rules.set_mode(
                    change.rule_id, "off", at=at, note=note or "", proposal_id=proposal_id
                )
                applied = f"{change.rule_id} switched off"
                update = {}
            self.apply_rules(runtime)
            done = change.model_copy(
                update={
                    **update,
                    "status": "approved",
                    "decided_at": at,
                    "note": (note or "").strip() or None,
                    "applied": applied,
                    "edited": edited,
                }
            )
            saved = await self._save_change(proposal, done)
            await self.changes.record(
                at,
                "rule",
                f"{proposal_id}/{change_id}",
                f"approved {describe_change(done)}{' (edited)' if edited else ''}: {applied}",
            )
            return saved, done

    async def reject_change(
        self, proposal_id: str, change_id: str, *, note: str | None = None
    ) -> tuple[Proposal, Change]:
        async with self.proposals.lock_changes:
            proposal, change = await self._open_change(proposal_id, change_id)
            at = self.now()
            done = change.model_copy(
                update={
                    "status": "rejected",
                    "decided_at": at,
                    "note": (note or "").strip() or None,
                }
            )
            saved = await self._save_change(proposal, done)
            await self.changes.record(
                at, "rule", f"{proposal_id}/{change_id}", f"rejected {describe_change(change)}"
            )
            return saved, done

    async def _open_change(self, proposal_id: str, change_id: str) -> tuple[Proposal, Change]:
        proposal = await self.proposals.get(proposal_id)
        for change in proposal.changes:
            if change.change_id == change_id:
                if proposal.status == "merged":
                    raise ChangeDecided(
                        f"{proposal_id} was merged into {proposal.merged_into}; decide there"
                    )
                if change.status != "waiting":
                    raise ChangeDecided(f"{change_id} was already {change.status}")
                if change.problem is not None:
                    raise ChangeDecided(f"{change_id} cannot be approved: {change.problem}")
                return proposal, change
        raise LookupError(f"{proposal_id} has no change {change_id}")

    @staticmethod
    def _edited_definition(proposed: RuleDefinition | None, edited: object) -> RuleDefinition:
        if edited is None:
            assert proposed is not None
            return proposed
        return check_definition(edited)

    async def _save_change(self, proposal: Proposal, change: Change) -> Proposal:
        changes = [change if c.change_id == change.change_id else c for c in proposal.changes]
        status = (
            "waiting"
            if any(c.status == "waiting" and c.problem is None for c in changes)
            else "decided"
        )
        saved = proposal.model_copy(update={"changes": changes, "status": status})
        await self.proposals.save(saved)
        return saved

    def now(self) -> datetime:
        return self.clock()
