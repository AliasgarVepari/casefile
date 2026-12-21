"""The simulated reviewer (docs/design.md, section 4). Only fast-forward uses it.

It decides each case from the simulator's answer key, so it lives here, in the one package
allowed to read it. Its reasons are written from the case's evidence (the features memory
keeps), never from the answer key: no scenario code, no mention of where the truth came from.
A memory filled by it must teach what a careful person would say, not leak the answers.
"""

import random
from dataclasses import dataclass

from app.domain.cases import CaseReport, Decision
from app.learning.features import Features
from app.scoring.scorecard import STRONGER_THAN_MONITOR
from app.simulator.ground_truth import ScenarioRecord

PATTERN = {
    "low_trade_cashout": "a cash-out: money in, almost no trading, money out",
    "bonus_abuse": "bonus abuse: linked new accounts collecting sign-up bonuses",
    "mirror_trading": "mirror trading: accounts taking opposite sides to move money between them",
    "card_testing": "card testing: failed deposits across cards, then one that works",
    "account_takeover": "an account takeover: an unfamiliar login, then money out",
    "hedging_ring": "a hedging ring: several accounts staking against each other at once",
    "structuring": "a structured cash-out: the money taken out in several smaller withdrawals",
    "multi_accounting": "multi-accounting: separate accounts paying out to one destination",
}


@dataclass(frozen=True)
class Verdict:
    decision: Decision
    reason: str


def evidence(features: Features) -> tuple[list[str], list[str]]:
    """Plain facts about a case, from its features: (suspicious, reassuring), most telling first.

    A fraud verdict cites the suspicious ones and a verdict of ordinary activity the reassuring
    ones, so a reason never clears a case by naming what made it look bad.
    """
    f = features.get
    suspicious: list[str] = []
    reassuring: list[str] = []
    withdrew = f("withdrawal_share", 0) > 0
    if withdrew and f("method_switch", 0):
        suspicious.append("the money left by a different method than it came in")
    elif withdrew:
        reassuring.append("the withdrawal went back to the method the money came from")
    if withdrew and f("turnover", 0) < 0.1:
        suspicious.append("almost none of the deposit was traded")
    elif f("turnover", 0) >= 1:
        reassuring.append("most of the deposit was traded first")
    if f("failed_deposits", 0) >= 1:
        if f("instruments", 0) <= 1:
            reassuring.append("every failed attempt used the same card")
        else:
            suspicious.append(f"{f('instruments', 0):.0f} different payment instruments were tried")
    unfamiliar = "country" if f("new_country", 0) else "device" if f("new_device", 0) else None
    if unfamiliar and f("credentials_changed", 0):
        suspicious.append(f"the login from a new {unfamiliar} was followed by changed credentials")
    elif unfamiliar:
        reassuring.append(f"nothing about the account was changed after the new {unfamiliar}")
    if f("accounts", 0) >= 2:
        if f("bonuses", 0) >= 2:
            suspicious.append(f"{f('accounts', 0):.0f} linked accounts collected sign-up bonuses")
        elif f("trades", 0) >= 6:
            suspicious.append("the linked accounts traded repeatedly")
        else:
            reassuring.append("the linked accounts took no bonuses")
    if not withdrew:
        reassuring.append("no money left the account")
    return suspicious, reassuring


class SimulatedReviewer:
    def __init__(self, rng: random.Random, *, error_rate: float = 0.0) -> None:
        self._rng = rng
        self.error_rate = error_rate

    def review(
        self, report: CaseReport, truth: ScenarioRecord | None, features: Features
    ) -> Verdict:
        """`truth` is the scenario run the case belongs to; None for ordinary traffic."""
        fraud = truth is not None and truth.fraud
        acted = report.recommended_action in STRONGER_THAN_MONITOR
        if fraud:
            assert truth is not None
            right = report.typology == truth.typology and acted
        else:
            right = report.typology == "no_fraud_found" or not acted
        if self.error_rate and self._rng.random() < self.error_rate:
            # A careless verdict: the wrong call, with a vague reason.
            if right:
                return Verdict("reject", "Not convinced by the case file.")
            return Verdict("approve", "Looks right to me.")
        suspicious, reassuring = evidence(features)
        if right and fraud:
            assert truth is not None
            return Verdict("approve", f"Agreed, this is {PATTERN[truth.typology]}.")
        if right:
            return Verdict("approve", f"Agreed, ordinary customer activity: {_join(reassuring)}.")
        if fraud:
            assert truth is not None
            return Verdict(
                "reject",
                f"This is {PATTERN[truth.typology]}, which the case file missed: "
                f"{_join(suspicious)}.",
            )
        return Verdict("reject", f"Ordinary customer activity, not fraud: {_join(reassuring)}.")


def _join(facts: list[str]) -> str:
    return " and ".join(facts[:2]) if facts else "the evidence does not support more"
