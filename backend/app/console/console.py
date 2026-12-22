"""What the console works on, kept for the life of the app (every world shares it): playbooks,
lesson drafts, settings and the change log, all in the learning database."""

import dataclasses
from datetime import datetime
from typing import TYPE_CHECKING

from app.agent.llm.base import LLMClient
from app.cases.agents import Agents, DailyBudget
from app.config import Settings
from app.console.settings import SPECS, SettingsStore, SettingView
from app.detection.config import DetectionConfig
from app.domain.clock import Clock, utcnow
from app.learning.changes import ChangeLog
from app.learning.db import learning_engine
from app.learning.drafts import DraftStore
from app.learning.playbooks import PlaybookStore

if TYPE_CHECKING:
    from app.runtime import Runtime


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

    async def open(self) -> None:
        for store in (self.changes, self.playbooks, self.drafts, self.settings):
            await store.create_schema()
        await self.settings.load()
        for name in ("playbook_max_tokens", "lesson_drafts_per_day"):
            SPECS[name].apply(None, self, self.settings.value(name))

    async def close(self) -> None:
        await self._engine.dispose()

    # --- for building a world ---

    def world_settings(self) -> Settings:
        """The app's settings with the console's overrides."""
        return self.base.model_copy(update=self.settings.overrides("settings"))

    def detection_config(self) -> DetectionConfig:
        return dataclasses.replace(DetectionConfig(), **self.settings.overrides("detection"))

    def take_draft_model(self, agents: Agents) -> tuple[LLMClient | None, str | None]:
        """The model for one lesson draft, using up a draft and a live investigation."""
        if self.draft_budget.remaining() <= 0:
            return None, "today's AI lesson drafts are used up"
        investigator = agents.take_live()
        if investigator is None:
            return None, agents.why_not_live() or "the live model is not available"
        self.draft_budget.take()
        return investigator.llm, None

    # --- settings ---

    async def set(self, name: str, value: float, runtime: "Runtime | None") -> SettingView:
        view = await self.settings.set(name, value, at=self.now())
        SPECS[name].apply(runtime, self, view.value)
        return view

    async def reset(self, name: str, runtime: "Runtime | None") -> SettingView:
        view = await self.settings.reset(name, at=self.now())
        SPECS[name].apply(runtime, self, view.value)
        return view

    def now(self) -> datetime:
        return self.clock()
