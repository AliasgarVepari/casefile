"""A no-model baseline for the evaluation: what the rules alone would conclude.

It reads only the opening message (the flag's code-generated facts), calls no tools except
the memory lookup when the investigator has a memory (which requires it), and submits a case
file that restates the rule: the rule's typology and an action graded by severity, or "no fraud
found" for a low flag. Comparing the agent with it shows what the model
adds over the rules. It is deterministic and free, so `make eval` uses it unless asked for the
real model.
"""

import json
from typing import Any, Literal

from app.agent.llm.base import Item, ModelTurn, ToolCall, ToolResult, ToolSpec, UserText
from app.agent.prompts import SUBMIT
from app.agent.tools import MEMORY_TOOL

TYPOLOGY = {
    "R1": "low_trade_cashout",
    "R2": "bonus_abuse",
    "R3": "mirror_trading",
    "R4": "card_testing",
    "R5": "account_takeover",
}
ACTION = {"high": "escalate", "medium": "request_documents", "low": "monitor"}
CONFIDENCE = {"high": 0.8, "medium": 0.5, "low": 0.2}


class RuleBaseline:
    model = "rules-baseline"
    mode: Literal["live", "recorded", "scripted"] = "scripted"

    async def next_turn(self, system: str, history: list[Item], tools: list[ToolSpec]) -> ModelTurn:
        opening = next(item for item in history if isinstance(item, UserText))
        facts = json.loads(opening.text[opening.text.index("{") :])
        offered = any(tool.name == MEMORY_TOOL for tool in tools)
        consulted = any(isinstance(i, ToolResult) and i.name == MEMORY_TOOL for i in history)
        if offered and not consulted:
            call = ToolCall("baseline-memory", MEMORY_TOOL, {"flag_id": facts["flag_id"]})
            return ModelTurn(tool_calls=[call])
        return ModelTurn(tool_calls=[ToolCall("baseline-submit", SUBMIT, case_file(facts))])


def case_file(facts: dict[str, Any]) -> dict[str, Any]:
    severity = facts["severity"]
    rule_id = facts["rule"].split()[0]
    events = facts["triggering_event_ids"][:50]  # the case file schema's limit
    return {
        "account_ids": facts["account_ids"],
        "summary": f"Rule {facts['rule']} raised a {severity} flag. No model looked further: "
        "this case file restates the rule's finding.",
        "timeline": [
            {"time": facts["raised_at"], "description": "Flag raised", "event_ids": events}
        ],
        "findings": [{"claim": facts["reason"], "evidence_event_ids": events}],
        # A rule approved from a proposal names its typology only in the console.
        "typology": (severity != "low" and TYPOLOGY.get(rule_id)) or "no_fraud_found",
        "innocent_explanation": "Not assessed: the baseline does not investigate.",
        "confidence": CONFIDENCE[severity],
        "recommended_action": ACTION[severity],
    }
