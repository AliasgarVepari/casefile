"""How alike two cases are: a closeness per feature, combined with weights per rule.

Plain arithmetic, no vectors and no model. Every weight and limit is a setting.
"""

from dataclasses import dataclass, field

from app.learning.features import Features, scaled

# Every rule weighs these.
COMMON: dict[str, float] = {"account_age_days": 1.0, "amount": 1.0, "severity": 1.0}
# What each rule's pattern turns on (docs/design.md, section 3).
BY_RULE: dict[str, dict[str, float]] = {
    "R1": {"withdrawal_share": 3, "turnover": 3, "method_switch": 3, "span_s": 2},
    "R2": {"accounts": 3, "bonuses": 3, "devices": 2, "instruments": 2},
    "R3": {"trades": 3, "accounts": 2, "span_s": 1},
    "R4": {"failed_deposits": 3, "instruments": 3, "span_s": 2},
    "R5": {
        "new_device": 3,
        "new_country": 3,
        "credentials_changed": 2,
        "method_switch": 2,
        "span_s": 2,
    },
}


@dataclass(frozen=True)
class MemoryConfig:
    # Past cases returned to the investigator, and how many of the closest are counted.
    top_k: int = 5
    count_k: int = 20
    # Overrides of the weights above, by rule.
    weights: dict[str, dict[str, float]] = field(default_factory=dict)

    def weights_for(self, rule_id: str, features: Features) -> dict[str, float]:
        if rule_id in self.weights:
            return self.weights[rule_id]
        if rule_id in BY_RULE:
            return {**COMMON, **BY_RULE[rule_id]}
        return dict.fromkeys(features, 1.0)  # a rule nobody has weighed yet


def closeness(a: float, b: float) -> float:
    """1 when equal, falling to 0 as the gap reaches the larger of the two."""
    largest = max(abs(a), abs(b))
    if largest == 0:
        return 1.0
    return 1.0 - min(1.0, abs(a - b) / largest)


def score(rule_id: str, current: Features, past: Features, config: MemoryConfig) -> float:
    """From 0 (nothing alike) to 1 (alike in every weighed feature)."""
    weights = config.weights_for(rule_id, current)
    total = sum(weights.values())
    if total == 0:
        return 0.0
    alike = sum(
        weight * closeness(scaled(name, current.get(name, 0.0)), scaled(name, past.get(name, 0.0)))
        for name, weight in weights.items()
    )
    return alike / total
