"""One rule-language definition per level 3 pattern: what a good proposal for each looks like.
Used by the rule-language tests and the scripted proposer."""

from typing import Any

from app.detection.data_rules import ActiveRule
from app.detection.language import RuleDefinition, check_definition


def _count(event: str, *where: dict[str, Any]) -> dict[str, Any]:
    return {"of": "count", "event": event, "where": list(where)}


STRUCTURING: dict[str, Any] = {
    "name": "Structured cash-out",
    "description": "Several withdrawals soon after a deposit, adding up to nearly all of it, "
    "with no trading in between.",
    "typology": "structuring",
    "on": "withdrawal_requested",
    "group_by": "account",
    "window_s": 60,
    "conditions": [
        {"measure": _count("withdrawal_requested"), "op": ">=", "value": 3},
        {"measure": _count("trade_opened"), "op": "<=", "value": 0},
        {
            "measure": {"of": "sum", "event": "withdrawal_requested", "field": "amount"},
            "per": {
                "of": "sum",
                "event": "deposit_attempt",
                "field": "amount",
                "where": [{"field": "status", "op": "==", "value": "succeeded"}],
            },
            "op": ">=",
            "value": 0.7,
        },
    ],
    "severity": "high",
}

ONE_WALLET: dict[str, Any] = {
    "name": "One wallet, many accounts",
    "description": "Several accounts withdraw to the same destination within seconds.",
    "typology": "multi_accounting",
    "on": "withdrawal_requested",
    "group_by": "instrument",
    "window_s": 60,
    "conditions": [
        {
            "measure": {"of": "distinct", "event": "withdrawal_requested", "field": "account"},
            "op": ">=",
            "value": 3,
        }
    ],
    "severity": "high",
}

CLONED_DEVICE: dict[str, Any] = {
    "name": "Credentials changed, then money out somewhere new",
    "description": "The password or email changes and a withdrawal to a destination the "
    "account never used follows within a minute.",
    "typology": "account_takeover",
    "on": "withdrawal_requested",
    "group_by": "account",
    "window_s": 60,
    "conditions": [
        {
            "measure": _count(
                "credentials_changed",
                {"field": "changed", "op": "in", "value": ["password", "email"]},
            ),
            "op": ">=",
            "value": 1,
        },
        {
            "measure": _count(
                "withdrawal_requested", {"field": "new_destination", "op": "==", "value": True}
            ),
            "op": ">=",
            "value": 1,
        },
    ],
    "severity": "high",
}

SCATTERED_CARDS: dict[str, Any] = {
    "name": "Small failed card deposits across new accounts",
    "description": "Several new accounts fail small card deposits within a minute.",
    "typology": "card_testing",
    "on": "deposit_attempt",
    "group_by": "all",
    "window_s": 60,
    "conditions": [
        {
            "measure": {
                "of": "distinct",
                "event": "deposit_attempt",
                "field": "account",
                "where": [
                    {"field": "status", "op": "==", "value": "failed"},
                    {"field": "amount", "op": "<=", "value": 5},
                    {"field": "account_age_s", "op": "<=", "value": 120},
                ],
            },
            "op": ">=",
            "value": 3,
        }
    ],
    "severity": "high",
}

HEDGING_RING: dict[str, Any] = {
    "name": "Hedging ring",
    "description": "Three or more accounts take both sides of one symbol within seconds, the "
    "two sides staking nearly the same.",
    "typology": "hedging_ring",
    "on": "trade_opened",
    "group_by": "symbol",
    "window_s": 12,
    "conditions": [
        {
            "measure": {"of": "distinct", "event": "trade_opened", "field": "account"},
            "op": ">=",
            "value": 3,
        },
        {
            "measure": {
                "of": "sum",
                "event": "trade_opened",
                "field": "stake",
                "where": [{"field": "direction", "op": "==", "value": "up"}],
            },
            "per": {
                "of": "sum",
                "event": "trade_opened",
                "field": "stake",
                "where": [{"field": "direction", "op": "==", "value": "down"}],
            },
            "op": ">=",
            "value": 0.9,
        },
        {
            "measure": {
                "of": "sum",
                "event": "trade_opened",
                "field": "stake",
                "where": [{"field": "direction", "op": "==", "value": "up"}],
            },
            "per": {
                "of": "sum",
                "event": "trade_opened",
                "field": "stake",
                "where": [{"field": "direction", "op": "==", "value": "down"}],
            },
            "op": "<=",
            "value": 1.1,
        },
    ],
    "severity": "medium",
}

FOR_SCENARIO: dict[str, dict[str, Any]] = {
    "X1": HEDGING_RING,
    "X2": STRUCTURING,
    "X3": ONE_WALLET,
    "X4": CLONED_DEVICE,
    "X5": SCATTERED_CARDS,
}


def definition(raw: dict[str, Any]) -> RuleDefinition:
    return check_definition(raw)


def active(raw: dict[str, Any], rule_id: str = "N1", mode: str = "live") -> ActiveRule:
    return ActiveRule(rule_id, 1, check_definition(raw), mode)  # type: ignore[arg-type]
