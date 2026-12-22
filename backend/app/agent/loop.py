"""The investigation loop: the model calls tools until it submits a case file that validates.

Limits (brief, section 8): 12 tool calls and 120 seconds per investigation (the brief said 60;
the owner raised it after the first live runs). A rejected case file
gets one repair attempt; a second rejection, a timeout or a provider error leaves the case for
a human. The submission tool is not counted as one of the 12 calls.
"""

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from app.agent.llm.base import (
    Item,
    LLMClient,
    LLMError,
    ModelTurn,
    NotRecorded,
    RateLimited,
    ToolCall,
    ToolResult,
    UserText,
)
from app.agent.prompts import (
    NUDGE,
    SUBMIT,
    SUBMIT_SPEC,
    SUBMIT_SPEC_WITH_MEMORY,
    SYSTEM,
    SYSTEM_WITH_MEMORY,
    opening,
)
from app.agent.tools import MEMORY_TOOL, InvestigationTools, ToolError
from app.agent.validator import CaseValidator
from app.domain.cases import CaseReport, CaseStatus, TraceEntry
from app.domain.flags import Flag


class PlaybookSource(Protocol):
    async def prompt_section(self, rule_id: str) -> tuple[str, dict[str, int]]:
        """Prompt text for a flag of this rule, and the playbook versions it holds."""
        ...


class RuleSource(Protocol):
    def prompt_section(self, rule_id: str) -> str:
        """What a rule approved from a proposal looks for, in words; empty for R1 to R5."""
        ...


@dataclass(frozen=True)
class Limits:
    max_tool_calls: int = 12
    timeout_s: float = 120.0
    # Model turns, including ones that only talk. Stops a model that never submits.
    max_turns: int = 20


@dataclass(frozen=True)
class Outcome:
    status: CaseStatus
    report: CaseReport | None = None
    errors: list[str] = field(default_factory=list)
    trace: list[TraceEntry] = field(default_factory=list)
    # The playbook versions in the prompt, by playbook (none without playbooks).
    playbooks: dict[str, int] = field(default_factory=dict)


def _ms(seconds: float) -> int:
    return round(seconds * 1000)


class _Run:
    """One investigation's state."""

    def __init__(self, investigator: "Investigator", flag: Flag) -> None:
        self.investigator = investigator
        self.flag = flag
        self.system = investigator.system
        self.playbooks: dict[str, int] = {}
        self.history: list[Item] = [opening(flag)]
        self.trace: list[TraceEntry] = []
        self.tool_calls = 0
        self.rejected_once = False
        self.consulted_memory = False

    def outcome(
        self, status: CaseStatus, *errors: str, report: CaseReport | None = None
    ) -> Outcome:
        return Outcome(status, report, list(errors), list(self.trace), dict(self.playbooks))

    async def turn(self) -> ModelTurn:
        llm, timer = self.investigator.llm, self.investigator.timer
        started = timer()
        turn = await llm.next_turn(self.system, self.history, self.investigator.specs)
        names = ", ".join(c.name for c in turn.tool_calls)
        self.trace.append(
            TraceEntry(
                kind="model",
                name=llm.model,
                summary=f"called {names}" if names else "replied without calling a tool",
                duration_ms=_ms(timer() - started),
                input_tokens=turn.input_tokens,
                output_tokens=turn.output_tokens,
            )
        )
        self.history.append(turn)
        return turn

    async def submit(self, call: ToolCall) -> Outcome | None:
        """Validate a case file. Returns the outcome if this ends the investigation."""
        started = self.investigator.timer()
        if self.investigator.requires_memory and not self.consulted_memory:
            errors = [f"Call {MEMORY_TOOL} with this flag's flag_id before submitting."]
            report = None
        else:
            checked = await self.investigator.validator.check(call.arguments, self.flag)
            errors, report = checked.errors, checked.report
        self.trace.append(
            TraceEntry(
                kind="validation",
                name=SUBMIT,
                summary="accepted" if report else f"{len(errors)} errors",
                duration_ms=_ms(self.investigator.timer() - started),
                error="; ".join(errors) or None,
            )
        )
        if report is not None:
            return self.outcome("awaiting_review", report=report)
        if self.rejected_once:
            return self.outcome("needs_manual", "the case file was rejected twice", *errors)
        self.rejected_once = True
        self.history.append(
            ToolResult(call.call_id, SUBMIT, {"accepted": False, "errors": errors}, is_error=True)
        )
        return None

    async def use_tool(self, call: ToolCall) -> None:
        investigator = self.investigator
        if self.tool_calls >= investigator.limits.max_tool_calls:
            message = f"Tool call limit reached. Call {SUBMIT} now."
            self.history.append(ToolResult(call.call_id, call.name, {"error": message}, True))
            self.trace.append(TraceEntry(kind="tool", name=call.name, error=message))
            return
        self.tool_calls += 1
        started = investigator.timer()
        try:
            output = await investigator.tools.call(call.name, call.arguments, flag=self.flag)
        except ToolError as error:
            result = ToolResult(call.call_id, call.name, {"error": str(error)}, is_error=True)
            entry_summary, entry_error = "", str(error)
        else:
            result = ToolResult(call.call_id, call.name, output.data)
            entry_summary, entry_error = output.summary, None
            if call.name == MEMORY_TOOL:
                self.consulted_memory = True
        self.history.append(result)
        self.trace.append(
            TraceEntry(
                kind="tool",
                name=call.name,
                arguments=call.arguments,
                summary=entry_summary,
                duration_ms=_ms(investigator.timer() - started),
                error=entry_error,
            )
        )

    async def run(self) -> Outcome:
        for _ in range(self.investigator.limits.max_turns):
            turn = await self.turn()
            if not turn.tool_calls:
                self.history.append(UserText(NUDGE))
                continue
            # Every call in the turn gets a result, as providers require, unless one ends it.
            for call in turn.tool_calls:
                if call.name == SUBMIT:
                    if (done := await self.submit(call)) is not None:
                        return done
                else:
                    await self.use_tool(call)
        turns = self.investigator.limits.max_turns
        return self.outcome("needs_manual", f"no accepted case file after {turns} model turns")


class Investigator:
    def __init__(
        self,
        llm: LLMClient,
        tools: InvestigationTools,
        validator: CaseValidator,
        limits: Limits | None = None,
        timer: Callable[[], float] = time.perf_counter,
        *,
        playbooks: PlaybookSource | None = None,
        rules: RuleSource | None = None,
    ) -> None:
        """With `playbooks`, the rule's playbook and the general one join the system prompt;
        with `rules`, what a rule approved from a proposal looks for."""
        self.llm = llm
        self.playbooks = playbooks
        self.rules = rules
        self.tools = tools
        self.validator = validator
        self.limits = limits or Limits()
        self.timer = timer
        # With a memory, the model is told about it and must consult it before submitting.
        # Recorded runs were made without one, and keep the prompt and schema they had.
        self.requires_memory = getattr(tools, "has_memory", False)
        self.system = SYSTEM_WITH_MEMORY if self.requires_memory else SYSTEM
        submit = SUBMIT_SPEC_WITH_MEMORY if self.requires_memory else SUBMIT_SPEC
        self.specs = [*tools.specs, submit]

    async def investigate(self, flag: Flag) -> Outcome:
        run = _Run(self, flag)
        try:
            async with asyncio.timeout(self.limits.timeout_s):
                if self.rules is not None:
                    run.system += self.rules.prompt_section(flag.rule_id)
                if self.playbooks is not None:
                    section, run.playbooks = await self.playbooks.prompt_section(flag.rule_id)
                    run.system += section
                return await run.run()
        except TimeoutError:
            return run.outcome("needs_manual", f"timed out after {self.limits.timeout_s:g} s")
        except RateLimited as error:
            return run.outcome("rate_limited", f"the model provider refused: {error}")
        except NotRecorded:
            raise  # not an outcome: the caller may investigate live instead
        except LLMError as error:
            return run.outcome("needs_manual", f"the model failed: {error}")
