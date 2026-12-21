"""The harder scenarios (design, section 5). Level 1 is the catalogue: F1 to F5 and D1 to D4.

Level 2 (H1 to H8) is what the rules grade wrongly: innocent customers graded high and fraud
graded low. Level 3 (X1 to X5) is fraud that raises no flag at all.

`SCENARIOS` holds all three levels. The director offers a level once the run has reached it
(`tests/test_scenario_levels.py`); `tests/test_levels.py` checks each scenario against the
rules among background traffic. `CATALOGUE` stays level 1 only: the evaluation, fast-forward
and the recordings use it.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from app.domain.flags import RuleId, Severity
from app.simulator.ground_truth import ScenarioCode, ScenarioTypology
from app.simulator.scenarios import misgraded, unflagged
from app.simulator.scenarios.catalogue import CATALOGUE
from app.simulator.scenarios.script import ScenarioSpec, Script


@dataclass(frozen=True)
class Graded:
    """The most severe flag a rule raises on the scenario's accounts."""

    rule_id: RuleId
    severity: Severity


@dataclass(frozen=True)
class LevelSpec:
    code: ScenarioCode
    name: str
    description: str
    level: Literal[2, 3]
    fraud: bool
    # Level 2 uses the typologies a case file can name. Level 3 may use new ones.
    typology: ScenarioTypology
    # Scenarios built around trading cannot start before there is a price.
    needs_prices: bool
    build: Callable[[Script], None]
    # What the rules do with it: one entry per rule that flags its accounts. Empty: no flag.
    expected: tuple[Graded, ...]
    # What in the events gives the answer away, to an investigator or to a new rule.
    tell: str


_HIGH, _LOW = Severity.HIGH, Severity.LOW

_SPECS = (
    LevelSpec(
        code="H1",
        name="Holiday on a new phone",
        description=(
            "A long-standing customer logs in abroad on a new phone, moves two-factor sign-in "
            "to it and withdraws part of the balance to a new e-wallet."
        ),
        level=2,
        fraud=False,
        typology="no_fraud_found",
        needs_prices=True,
        build=misgraded.holiday_new_phone,
        expected=(Graded("R5", _HIGH),),
        tell=(
            "Only two-factor or the phone number changes, never the password or email; about "
            "a quarter of the balance is withdrawn; the customer trades before and after."
        ),
    ),
    LevelSpec(
        code="H2",
        name="Family of three",
        description=(
            "Three people in one home sign up on the same device and connection, and each "
            "collects the signup bonus."
        ),
        level=2,
        fraud=False,
        typology="no_fraud_found",
        needs_prices=True,
        build=misgraded.family_of_three,
        expected=(Graded("R2", _HIGH),),
        tell=(
            "Each pays in 50 USD or more with an instrument of their own and trades for "
            "themselves, with different stakes; nobody withdraws."
        ),
    ),
    LevelSpec(
        code="H3",
        name="Bank declines the cards",
        description=(
            "A long-standing customer's bank refuses three of their cards in a row; the same "
            "deposit then goes through by e-wallet."
        ),
        level=2,
        fraud=False,
        typology="no_fraud_found",
        needs_prices=True,
        build=misgraded.bank_declines,
        expected=(Graded("R4", _HIGH),),
        tell=(
            "The same real amount every time, each refusal by the issuer, five seconds or "
            "more apart, the first card one on file; the customer then trades."
        ),
    ),
    LevelSpec(
        code="H4",
        name="Mistyped deposit",
        description=(
            "A long-standing customer deposits ten times what they meant to, hardly trades, "
            "and sends the excess back by their other payment method."
        ),
        level=2,
        fraud=False,
        typology="no_fraud_found",
        needs_prices=True,
        build=misgraded.mistyped_deposit,
        expected=(Graded("R1", _HIGH),),
        tell=(
            "Both instruments were on file already; exactly nine tenths of the deposit go "
            "back; the customer then trades with what is left."
        ),
    ),
    LevelSpec(
        code="H5",
        name="One-card testing",
        description=(
            "A new account tries one card again and again with tiny amounts until it works, "
            "then deposits a large amount with it."
        ),
        level=2,
        fraud=True,
        typology="card_testing",
        needs_prices=False,
        build=misgraded.one_card_testing,
        expected=(Graded("R4", _LOW),),
        tell=(
            "A brand-new account; four or more failures of 5 USD or less, the amount "
            "changing; 300 USD or more seconds after the first success; no trading."
        ),
    ),
    LevelSpec(
        code="H6",
        name="Takeover through a planted wallet",
        description=(
            "Login from a new device in the home country, nothing changed; a token deposit "
            "from a new wallet, one trade, then nearly the whole balance withdrawn to it."
        ),
        level=2,
        fraud=True,
        typology="account_takeover",
        needs_prices=True,
        build=misgraded.planted_wallet_takeover,
        expected=(Graded("R5", _LOW),),
        tell=(
            "The destination was first seen seconds earlier, in a deposit of 25 USD or less "
            "made from the new device; it is not on file; nine tenths of the balance go."
        ),
    ),
    LevelSpec(
        code="H7",
        name="Pass-through",
        description=(
            "A long-standing customer receives a deposit from a card never seen on the "
            "account, trades a little, and withdraws nearly all of it to their own card."
        ),
        level=2,
        fraud=True,
        typology="low_trade_cashout",
        needs_prices=True,
        build=misgraded.pass_through,
        expected=(Graded("R1", _LOW),),
        tell=(
            "The money comes in from one card and leaves to another: the same method, a "
            "different instrument. The card that paid is not on file."
        ),
    ),
    LevelSpec(
        code="H8",
        name="Mirror pair at one address",
        description=(
            "Two accounts on one device, one new and without a bonus, take opposite sides of "
            "the same trades with slightly different stakes, three seconds apart."
        ),
        level=2,
        fraud=True,
        typology="mirror_trading",
        needs_prices=True,
        build=misgraded.mirror_pair_at_one_address,
        expected=(Graded("R2", _LOW),),
        tell=(
            "Every trade is answered by the other account: the same symbol, the opposite "
            "direction, a stake within 15%, two and a half to four seconds later."
        ),
    ),
    LevelSpec(
        code="X1",
        name="Hedging ring",
        description=(
            "Three or four unconnected accounts split both sides of the same trades with "
            "uneven stakes, seconds apart, all ending together."
        ),
        level=3,
        fraud=True,
        typology="hedging_ring",
        needs_prices=True,
        build=unflagged.hedging_ring,
        expected=(),
        tell=(
            "Round after round the same accounts trade one symbol within ten seconds; the two "
            "sides come to within 10% of each other and every position ends at once."
        ),
    ),
    LevelSpec(
        code="X2",
        name="Structured cash-out",
        description=(
            "Deposit by one method, no trading, then the money leaves by another method in "
            "several withdrawals, each under half the deposit."
        ),
        level=3,
        fraud=True,
        typology="structuring",
        needs_prices=False,
        build=unflagged.structured_cashout,
        expected=(),
        tell=(
            "Three to five withdrawals to one destination within 40 seconds of the deposit "
            "add up to nearly all of it; nothing was traded."
        ),
    ),
    LevelSpec(
        code="X3",
        name="One wallet, many accounts",
        description=(
            "Long-standing accounts with their own devices, addresses and cards all withdraw "
            "most of their balance to the same new wallet within seconds."
        ),
        level=3,
        fraud=True,
        typology="multi_accounting",
        needs_prices=False,
        build=unflagged.one_wallet,
        expected=(),
        tell=(
            "Three or four accounts, none of them new, withdraw to one destination within 20 "
            "seconds; it is on file for none of them."
        ),
    ),
    LevelSpec(
        code="X4",
        name="Takeover on a cloned device",
        description=(
            "Login with the customer's own device fingerprint from a new address in the home "
            "country, credentials changed, the balance withdrawn somewhere new."
        ),
        level=3,
        fraud=True,
        typology="account_takeover",
        needs_prices=False,
        build=unflagged.cloned_device_takeover,
        expected=(),
        tell=(
            "The password or email changes, then most of the balance goes to a destination "
            "never used, all from an address the account has not used before."
        ),
    ),
    LevelSpec(
        code="X5",
        name="Scattered card testing",
        description=(
            "New accounts on different devices and addresses each try two cards that fail, "
            "and some a third that works: never three failures on one account."
        ),
        level=3,
        fraud=True,
        typology="card_testing",
        needs_prices=False,
        build=unflagged.scattered_card_testing,
        expected=(),
        tell=(
            "A run of new accounts from one country, each failing twice with different cards "
            "for 5 USD or less within seconds of signing up; none trades."
        ),
    ),
)

LEVELS: dict[str, LevelSpec] = {spec.code: spec for spec in _SPECS}

AnySpec = ScenarioSpec | LevelSpec
# Every scenario, level 1 first, in a fixed order (the random mix picks from it).
SCENARIOS: dict[str, AnySpec] = {**CATALOGUE, **LEVELS}
TOP_LEVEL = max(spec.level for spec in SCENARIOS.values())
