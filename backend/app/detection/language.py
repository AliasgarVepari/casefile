"""Rules as data (docs/design.md, section 7): the small language new rules are written in.

A rule looks at the events of one group (an account, everyone tied to one device, address or
payment instrument, everyone trading one symbol, or everyone) within a time window, measures
them (counts, sums, distinct values, and ratios of two of those), and matches when every
condition holds. It is checked each time an event of its `on` type arrives.

`check_definition` is the only way a definition gets in: the AI proposes one, a person may edit
it, and code checks it before it is saved. A definition names patterns, never a customer: a
test may compare a number, a yes/no fact or one of a fixed list of words (a payment method, a
trade direction), but never a fingerprint, address, symbol or ID. Those can only be counted.
"""

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.domain.cases import Typology
from app.domain.events import EventType
from app.domain.flags import Severity

GroupBy = Literal["account", "device", "ip", "instrument", "symbol", "all"]
Op = Literal["==", "!=", "<", "<=", ">", ">=", "in"]
CompareOp = Literal["<", "<=", ">", ">=", "=="]
FieldKind = Literal["number", "flag", "choice", "key"]

MAX_WINDOW_S = 3_600.0
MAX_CONDITIONS = 6
MAX_HIGH_IF = 4
MAX_TESTS = 4
NAME_MAX_CHARS = 60
DESCRIPTION_MAX_CHARS = 300


class FieldInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: FieldKind
    # For "choice": the words it can take.
    choices: tuple[str, ...] = ()


_N = FieldInfo(kind="number")
_FLAG = FieldInfo(kind="flag")
_KEY = FieldInfo(kind="key")
_METHOD = FieldInfo(kind="choice", choices=("card", "ewallet", "bank_transfer", "crypto"))

# What every event has: its account, and how long ago that account signed up (seconds; unknown
# for an account the detector has no profile of, and then no test on it holds).
COMMON_FIELDS: dict[str, FieldInfo] = {"account": _KEY, "account_age_s": _N}

# Per event type: the payload fields a rule may use, and the facts code derives when the event
# arrives (new_device, new_ip, new_country, new_destination). Display names are left out: they
# are text a customer typed.
FIELDS: dict[EventType, dict[str, FieldInfo]] = {
    EventType.ACCOUNT_OPENED: {"country": _KEY, "device_fp": _KEY, "ip": _KEY},
    EventType.LOGIN: {
        "device_fp": _KEY,
        "ip": _KEY,
        "country": _KEY,
        "new_device": _FLAG,
        "new_ip": _FLAG,
        "new_country": _FLAG,
    },
    EventType.CREDENTIALS_CHANGED: {
        "changed": FieldInfo(kind="choice", choices=("password", "email", "phone", "two_factor")),
        "device_fp": _KEY,
        "ip": _KEY,
    },
    EventType.DEPOSIT_ATTEMPT: {
        "amount": _N,
        "method": _METHOD,
        "instrument_fp": _KEY,
        "status": FieldInfo(kind="choice", choices=("succeeded", "failed")),
        "failure_reason": _KEY,
    },
    EventType.BONUS_CREDITED: {"amount": _N},
    EventType.TRADE_OPENED: {
        "symbol": _KEY,
        "direction": FieldInfo(kind="choice", choices=("up", "down")),
        "stake": _N,
        "duration_s": _N,
    },
    EventType.TRADE_SETTLED: {"symbol": _KEY, "payout": _N},
    EventType.WITHDRAWAL_REQUESTED: {
        "amount": _N,
        "method": _METHOD,
        "destination_fp": _KEY,
        "new_destination": _FLAG,
    },
}


def fields_of(event: EventType) -> dict[str, FieldInfo]:
    return {**COMMON_FIELDS, **FIELDS[event]}


class Test(BaseModel):
    """One test on an event's field, such as status == failed or amount <= 5."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    field: str
    op: Op
    value: float | bool | str | list[str]


class Measure(BaseModel):
    """What to measure over the group's events of one type that pass every test."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    of: Literal["count", "sum", "distinct"]
    event: EventType
    # sum: a number field. distinct: any field but a number. count: none.
    field: str | None = None
    where: list[Test] = Field(default_factory=list)


class Condition(BaseModel):
    """measure (divided by `per`, when given) compared with a value."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    measure: Measure
    per: Measure | None = None
    op: CompareOp
    value: float


class RuleDefinition(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    description: str
    # The fraud it looks for, which the investigator and the baseline start from.
    typology: Typology
    # The event that makes the rule look.
    on: EventType
    group_by: GroupBy
    window_s: float
    conditions: list[Condition]
    # How a match is graded, unless every `high_if` condition holds too: then high.
    severity: Severity = Severity.MEDIUM
    high_if: list[Condition] = Field(default_factory=list)


class DefinitionRefused(ValueError):
    """The definition breaks the language's rules. The message lists every problem."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


# What a value in a definition must never look like: an ID or fingerprint (word_with_digit3),
# an address, or an email.
_ID_LIKE = re.compile(r"\b[A-Za-z]+_[A-Za-z0-9_]*\d[A-Za-z0-9_]*\b")
_IP_LIKE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b|\b[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,}\b")
_EMAIL_LIKE = re.compile(r"\S+@\S+\.\S+")


def check_definition(raw: object) -> RuleDefinition:
    """The definition, parsed and checked, or DefinitionRefused naming every problem."""
    try:
        definition = raw if isinstance(raw, RuleDefinition) else RuleDefinition.model_validate(raw)
    except ValidationError as error:
        problems = [
            f"{'.'.join(str(p) for p in e['loc']) or 'definition'}: {e['msg']}"
            for e in error.errors()
        ]
        raise DefinitionRefused(problems) from None
    problems: list[str] = []
    name = " ".join(definition.name.split())
    description = " ".join(definition.description.split())
    if not name:
        problems.append("name: give the rule a short name")
    if len(name) > NAME_MAX_CHARS:
        problems.append(f"name: at most {NAME_MAX_CHARS} characters")
    if not description:
        problems.append("description: say in a sentence what the rule looks for")
    if len(description) > DESCRIPTION_MAX_CHARS:
        problems.append(f"description: at most {DESCRIPTION_MAX_CHARS} characters")
    for label, text in (("name", name), ("description", description)):
        if _ID_LIKE.search(text) or _IP_LIKE.search(text) or _EMAIL_LIKE.search(text):
            problems.append(f"{label}: describe the pattern, not an ID, address or fingerprint")
    if definition.typology == "no_fraud_found":
        problems.append("typology: a rule looks for fraud; no_fraud_found is not one")
    if not 1 <= definition.window_s <= MAX_WINDOW_S:
        problems.append(f"window_s: from 1 to {MAX_WINDOW_S:g} seconds")
    if not definition.conditions:
        problems.append("conditions: at least one")
    if len(definition.conditions) > MAX_CONDITIONS:
        problems.append(f"conditions: at most {MAX_CONDITIONS}")
    if len(definition.high_if) > MAX_HIGH_IF:
        problems.append(f"high_if: at most {MAX_HIGH_IF}")
    if definition.high_if and definition.severity is Severity.HIGH:
        problems.append("high_if: the rule already grades every match high")
    for where, conditions in (
        ("conditions", definition.conditions),
        ("high_if", definition.high_if),
    ):
        for i, condition in enumerate(conditions):
            problems += _condition_problems(f"{where}[{i}]", condition)
    if not any(_mentions(c, definition.on) for c in definition.conditions):
        problems.append(
            f"conditions: at least one must measure {definition.on.value} events, the event "
            "the rule looks on"
        )
    if problems:
        raise DefinitionRefused(problems)
    return definition.model_copy(update={"name": name, "description": description})


def _mentions(condition: Condition, event: EventType) -> bool:
    return condition.measure.event is event or (
        condition.per is not None and condition.per.event is event
    )


def _condition_problems(where: str, condition: Condition) -> list[str]:
    problems = _measure_problems(f"{where}.measure", condition.measure)
    if condition.per is not None:
        problems += _measure_problems(f"{where}.per", condition.per)
    if condition.value < 0:
        problems.append(f"{where}.value: measures are never negative")
    return problems


def _measure_problems(where: str, measure: Measure) -> list[str]:
    problems: list[str] = []
    known = fields_of(measure.event)
    if measure.of == "count":
        if measure.field is not None:
            problems.append(f"{where}.field: a count takes no field")
    elif measure.field is None:
        problems.append(f"{where}.field: a {measure.of} needs a field")
    elif measure.field not in known:
        problems.append(f"{where}.field: {measure.event.value} has no field {measure.field}")
    elif measure.of == "sum" and known[measure.field].kind != "number":
        problems.append(f"{where}.field: only a number can be summed")
    elif measure.of == "distinct" and known[measure.field].kind == "number":
        problems.append(f"{where}.field: count distinct values of a word field, not a number")
    if len(measure.where) > MAX_TESTS:
        problems.append(f"{where}.where: at most {MAX_TESTS} tests")
    for i, test in enumerate(measure.where):
        problems += test_problems_of(f"{where}.where[{i}]", test, known)
    return problems


def test_problems_of(where: str, test: Test, known: dict[str, FieldInfo]) -> list[str]:
    info = known.get(test.field)
    if info is None:
        return [f"{where}.field: no field {test.field} on this event"]
    value = test.value
    if info.kind == "key":
        return [
            f"{where}: {test.field} identifies someone or something; it can be counted "
            "(distinct), not tested"
        ]
    if info.kind == "number":
        ok = test.op != "in" and isinstance(value, int | float) and not isinstance(value, bool)
        return [] if ok else [f"{where}: compare {test.field} with a number"]
    if info.kind == "flag":
        ok = test.op in ("==", "!=") and isinstance(value, bool)
        return [] if ok else [f"{where}: {test.field} is yes or no: use == true or == false"]
    words = value if isinstance(value, list) else [value]
    if test.op == "in" and not isinstance(value, list):
        return [f"{where}: 'in' takes a list of words"]
    if test.op not in ("==", "!=", "in"):
        return [f"{where}: {test.field} is a word: use ==, != or in"]
    if test.op != "in" and isinstance(value, list):
        return [f"{where}: use 'in' with a list"]
    bad = [w for w in words if not isinstance(w, str) or w not in info.choices]
    if bad:
        return [f"{where}: {test.field} is one of {', '.join(info.choices)}"]
    return []


# --- in words, for flag reasons, prompts and the console ---

_OP_WORDS = {"<": "<", "<=": "≤", ">": ">", ">=": "≥", "==": "=", "!=": "≠", "in": "in"}


def describe_measure(measure: Measure) -> str:
    what = measure.event.value
    if measure.of == "count":
        text = f"{what} events"
    elif measure.of == "sum":
        text = f"total {measure.field} of {what}"
    else:
        text = f"distinct {measure.field} in {what}"
    if measure.where:
        text += " where " + " and ".join(describe_test(t) for t in measure.where)
    return text


def describe_test(test: Test) -> str:
    value: Any = test.value
    if isinstance(value, list):
        value = "[" + ", ".join(value) + "]"
    elif isinstance(value, bool):
        value = "yes" if value else "no"
    elif isinstance(value, float):
        value = f"{value:g}"
    return f"{test.field} {_OP_WORDS[test.op]} {value}"


def describe_condition(condition: Condition) -> str:
    left = describe_measure(condition.measure)
    if condition.per is not None:
        left = f"({left}) / ({describe_measure(condition.per)})"
    return f"{left} {_OP_WORDS[condition.op]} {condition.value:g}"


def describe_definition(definition: RuleDefinition) -> str:
    """The whole rule in a few plain lines."""
    group = {
        "account": "each account",
        "device": "the accounts on one device",
        "ip": "the accounts on one address",
        "instrument": "the accounts using one payment instrument",
        "symbol": "everyone trading one symbol",
        "all": "all accounts together",
    }[definition.group_by]
    lines = [
        f"On each {definition.on.value} event, looks at {group} over the last "
        f"{definition.window_s:g} s. Matches when:",
        *(f"- {describe_condition(c)}" for c in definition.conditions),
        f"Graded {definition.severity.value}.",
    ]
    if definition.high_if:
        lines[-1] = f"Graded {definition.severity.value}; high when also:"
        lines += [f"- {describe_condition(c)}" for c in definition.high_if]
    return "\n".join(lines)
