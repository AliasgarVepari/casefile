"""Each rule against hand-built event sequences: when it fires, when it must not, and how severe."""

import random
from datetime import UTC, datetime, timedelta

import pytest

from app.detection import DetectionConfig, Detector
from app.domain.accounts import Account, BehaviourProfile, PaymentInstrument
from app.domain.events import (
    AccountOpened,
    BonusCredited,
    CredentialsChanged,
    DepositAttempt,
    Event,
    Login,
    Payload,
    TradeOpened,
    WithdrawalRequested,
    new_event,
)
from app.domain.flags import Flag
from app.domain.ids import IdGenerator
from tests.helpers import FakeClock

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
HOME_CARD = PaymentInstrument(fingerprint="card_fp_aaaa01", method="card")


def account(account_id: str, **changes: object) -> Account:
    values: dict[str, object] = {
        "account_id": account_id,
        "display_name": "Zib Fizzlewick",
        "country": "GB",
        "signed_up_at": T0 - timedelta(days=100),
        "home_ip": f"10.1.0.{int(account_id[-2:])}",
        "devices": (f"dev_fp_home{account_id[-2:]}",),
        "instruments": (HOME_CARD,),
        "profile": BehaviourProfile.ACTIVE,
    }
    return Account(**{**values, **changes})  # type: ignore[arg-type]


class Feed:
    """Builds events at chosen seconds after T0 and runs them through a detector."""

    def __init__(self, config: DetectionConfig | None = None, profiles: tuple[Account, ...] = ()):
        self.clock = FakeClock(T0)
        self.ids = IdGenerator(self.clock, random.Random(1))
        self.detector = Detector(
            IdGenerator(self.clock, random.Random(2)),
            config=config or DetectionConfig(),
            clock=self.clock,
            profiles=profiles,
        )
        self.flags: list[Flag] = []

    def at(self, seconds: float, account_id: str, payload: Payload) -> Event:
        self.clock.now = T0 + timedelta(seconds=seconds)
        event = new_event(self.ids, account_id, self.clock(), payload)
        self.flags += self.detector.process(event)
        return event

    def raised(self, rule_id: str) -> list[Flag]:
        """New flags this rule raised, in order (status as raised)."""
        return [f for f in self.flags if f.rule_id == rule_id and f.status == "open"]

    # shorthand for the common payloads
    def login(self, s: float, who: str, device: str, ip: str, country: str = "GB") -> Event:
        return self.at(s, who, Login(device_fp=device, ip=ip, country=country))

    def opened(self, s: float, who: str, device: str, ip: str, country: str = "GB") -> Event:
        return self.at(
            s,
            who,
            AccountOpened(display_name="Norp Oddsocks", country=country, device_fp=device, ip=ip),
        )

    def deposit(
        self,
        s: float,
        who: str,
        amount: float,
        instrument: str = "card_fp_aaaa01",
        method: str = "card",
        failed: str | None = None,
    ) -> Event:
        payload = DepositAttempt(
            amount=amount,
            method=method,  # type: ignore[arg-type]
            instrument_fp=instrument,
            status="failed" if failed else "succeeded",
            failure_reason=failed,
        )
        return self.at(s, who, payload)

    def trade(
        self, s: float, who: str, stake: float, direction: str = "up", symbol: str = "R_50"
    ) -> Event:
        payload = TradeOpened(
            trade_id=f"trd_{s}_{who}",
            symbol=symbol,
            direction=direction,  # type: ignore[arg-type]
            stake=stake,
            entry_quote=80.0,
            duration_s=5.0,
        )
        return self.at(s, who, payload)

    def withdraw(
        self, s: float, who: str, amount: float, destination: str, method: str = "card"
    ) -> Event:
        payload = WithdrawalRequested(
            amount=amount,
            method=method,  # type: ignore[arg-type]
            destination_fp=destination,
        )
        return self.at(s, who, payload)

    def bonus(self, s: float, who: str) -> Event:
        return self.at(s, who, BonusCredited(amount=10.0))

    def change(self, s: float, who: str, device: str, ip: str) -> Event:
        return self.at(s, who, CredentialsChanged(changed="password", device_fp=device, ip=ip))


def ids(*events: Event) -> list[str]:
    return sorted(e.event_id for e in events)


# --- R1 low-trade cash-out ---


def test_r1_flags_a_deposit_withdrawn_elsewhere_with_almost_no_trading() -> None:
    f = Feed()
    d = f.deposit(3, "acc_01", 1000)
    t = f.trade(10, "acc_01", 10)
    w = f.withdraw(25, "acc_01", 950, "crypto_fp_bbbb02", method="crypto")

    [flag] = f.raised("R1")
    assert flag.account_ids == ["acc_01"]
    assert flag.triggering_event_ids == ids(d, t, w)
    assert flag.severity == "high"
    assert "crypto" in flag.reason


def test_r1_is_loose_enough_to_catch_a_winner_cashing_out_but_rates_it_low() -> None:
    f = Feed()
    f.deposit(3, "acc_01", 1000)
    for s in range(6, 12):
        f.trade(s, "acc_01", 100)  # 60% of the deposit traded
    f.withdraw(30, "acc_01", 1100, "card_fp_aaaa01")  # same card it came from

    [flag] = f.raised("R1")
    assert flag.severity == "low"


@pytest.mark.parametrize(
    ("label", "same_method", "turnover"),
    [("method differs", False, 500), ("hardly traded", True, 20)],
)
def test_r1_is_medium_when_only_one_warning_sign_is_present(
    label: str, same_method: bool, turnover: float
) -> None:
    f = Feed()
    f.deposit(3, "acc_01", 1000)
    f.trade(8, "acc_01", turnover)
    method = "card" if same_method else "ewallet"
    f.withdraw(30, "acc_01", 900, "card_fp_aaaa01" if same_method else "wallet_fp_c1", method)

    assert [flag.severity for flag in f.raised("R1")] == ["medium"], label


def test_r1_ignores_accounts_that_traded_more_than_they_deposited() -> None:
    f = Feed()
    f.deposit(3, "acc_01", 1000)
    for s in range(6, 17):
        f.trade(s, "acc_01", 100)
    f.withdraw(30, "acc_01", 900, "crypto_fp_bbbb02", method="crypto")

    assert f.raised("R1") == []


def test_r1_ignores_small_withdrawals() -> None:
    f = Feed()
    f.deposit(3, "acc_01", 1000)
    f.withdraw(30, "acc_01", 499, "crypto_fp_bbbb02", method="crypto")

    assert f.raised("R1") == []


def test_r1_ignores_deposits_outside_its_window_and_failed_deposits() -> None:
    f = Feed()
    f.deposit(0, "acc_01", 1000)
    f.deposit(50, "acc_01", 1000, failed="issuer_declined")
    f.withdraw(61, "acc_01", 900, "crypto_fp_bbbb02", method="crypto")

    assert f.raised("R1") == []


# --- R2 shared device or instrument among new accounts ---


def test_r2_flags_a_ring_of_new_accounts_on_one_device_collecting_bonuses() -> None:
    f = Feed()
    evidence = []
    for i, s in enumerate((0, 8, 16)):
        who = f"acc_2{i}"
        evidence.append(f.opened(s, who, "dev_fp_ring", f"10.9.0.{i}"))
        evidence.append(f.bonus(s + 3, who))

    flags = f.raised("R2")
    assert [flag.severity for flag in flags] == ["medium", "high"]
    final = flags[-1]
    assert final.account_ids == ["acc_20", "acc_21", "acc_22"]
    assert final.triggering_event_ids == ids(*evidence)
    assert final.supersedes == [flags[0].flag_id]
    assert [flag.flag_id for flag in f.detector.open_flags] == [final.flag_id]


def test_r2_flags_new_accounts_sharing_a_card() -> None:
    f = Feed()
    for i, s in enumerate((0, 8, 16)):
        who = f"acc_3{i}"
        f.opened(s, who, f"dev_fp_own{i}", f"10.9.1.{i}")
        f.deposit(s + 1, who, 10, instrument="card_fp_shared")
        f.bonus(s + 3, who)

    assert f.raised("R2")[-1].severity == "high"
    assert f.raised("R2")[-1].account_ids == ["acc_30", "acc_31", "acc_32"]


def test_r2_is_loose_enough_to_catch_a_household_but_rates_it_low() -> None:
    home = account("acc_01")
    f = Feed(profiles=(home,))
    f.login(0, "acc_01", home.devices[0], home.home_ip)
    f.opened(4, "acc_40", home.devices[0], home.home_ip)  # shares the device and the address

    [flag] = f.raised("R2")  # one flag, not one per shared thing
    assert flag.account_ids == ["acc_01", "acc_40"]
    assert flag.severity == "low"


def test_r2_needs_a_new_account_in_the_group() -> None:
    a, b = account("acc_01"), account("acc_02")
    f = Feed(profiles=(a, b))
    f.login(0, "acc_01", "dev_fp_cafe", "10.7.7.7")
    f.login(5, "acc_02", "dev_fp_cafe", "10.7.7.7")

    assert f.raised("R2") == []


def test_r2_forgets_links_older_than_its_window() -> None:
    f = Feed()
    f.opened(0, "acc_50", "dev_fp_old", "10.9.2.1")
    f.opened(301, "acc_51", "dev_fp_old", "10.9.2.2")

    assert f.raised("R2") == []


# --- R3 mirror trading ---


def mirror(f: Feed, s: float, stake: float, gap: float = 1.0, symbol: str = "R_50") -> None:
    f.trade(s, "acc_01", stake, "up", symbol)
    f.trade(s + gap, "acc_02", stake, "down", symbol)


def test_r3_flags_two_accounts_repeatedly_taking_opposite_sides() -> None:
    f = Feed()
    for s, stake in ((0, 50), (6, 80), (12, 35)):
        mirror(f, s, stake)

    [flag] = f.raised("R3")
    assert flag.account_ids == ["acc_01", "acc_02"]
    assert len(flag.triggering_event_ids) == 6
    assert flag.severity == "high"


def test_r3_needs_three_pairs() -> None:
    f = Feed()
    mirror(f, 0, 50)
    mirror(f, 6, 80)

    assert f.raised("R3") == []


@pytest.mark.parametrize("variant", ["too far apart", "same side", "other stake", "other symbol"])
def test_r3_only_counts_exact_mirrors(variant: str) -> None:
    f = Feed()
    for s in (0, 6, 12):
        f.trade(s, "acc_01", 50, "up", "R_50")
        f.trade(
            s + (2.5 if variant == "too far apart" else 1),
            "acc_02",
            51 if variant == "other stake" else 50,
            "up" if variant == "same side" else "down",
            "R_75" if variant == "other symbol" else "R_50",
        )

    assert f.raised("R3") == []


def test_r3_pairs_must_fall_inside_its_window() -> None:
    f = Feed()
    for s in (0, 70, 140):
        mirror(f, s, 50)

    assert f.raised("R3") == []


def test_r3_raises_one_flag_however_long_the_pair_keeps_going() -> None:
    f = Feed()
    for s in range(0, 60, 6):
        mirror(f, s, 50)

    assert len(f.raised("R3")) == 1


# --- R4 card testing ---


def test_r4_flags_many_cards_failing_then_one_working() -> None:
    f = Feed()
    failures = [
        f.deposit(2 + 3 * i, "acc_60", 1, instrument=f"card_fp_t{i}", failed="issuer_declined")
        for i in range(6)
    ]
    success = f.deposit(22, "acc_60", 20, instrument="card_fp_t9")

    [flag] = f.raised("R4")
    assert flag.severity == "high"
    assert flag.triggering_event_ids == ids(*failures, success)


def test_r4_is_loose_enough_to_catch_a_fumbled_card_but_rates_it_low() -> None:
    f = Feed()
    for s in (3, 9, 16):
        f.deposit(s, "acc_01", 100, failed="authentication_failed")
    f.deposit(23, "acc_01", 100)

    [flag] = f.raised("R4")
    assert flag.severity == "low"


def test_r4_needs_three_failures_inside_its_window_then_a_success() -> None:
    f = Feed()
    f.deposit(0, "acc_01", 100, failed="issuer_declined")
    f.deposit(40, "acc_01", 100, instrument="card_fp_x", failed="issuer_declined")
    f.deposit(50, "acc_01", 100, instrument="card_fp_y", failed="issuer_declined")
    f.deposit(65, "acc_01", 100)  # the first failure is now outside the window

    g = Feed()
    for s in (0, 5, 10, 15, 20):
        g.deposit(s, "acc_01", 1, instrument=f"card_fp_n{s}", failed="issuer_declined")

    assert f.raised("R4") == []
    assert g.raised("R4") == []  # no success yet


# --- R5 account takeover ---


def test_r5_flags_a_stranger_changing_credentials_and_withdrawing_somewhere_new() -> None:
    victim = account("acc_01")
    f = Feed(profiles=(victim,))
    login = f.login(0, "acc_01", "dev_fp_stranger", "10.12.0.9", country="NG")
    change = f.change(5, "acc_01", "dev_fp_stranger", "10.12.0.9")
    w = f.withdraw(22, "acc_01", 500, "crypto_fp_new", method="crypto")

    [flag] = f.raised("R5")
    assert flag.severity == "high"
    assert flag.triggering_event_ids == ids(login, change, w)


def test_r5_is_loose_enough_to_catch_a_traveller_but_rates_it_low() -> None:
    traveller = account("acc_01")
    f = Feed(profiles=(traveller,))
    f.login(0, "acc_01", traveller.devices[0], "10.3.0.9", country="FR")
    f.withdraw(25, "acc_01", 50, HOME_CARD.fingerprint)

    [flag] = f.raised("R5")
    assert flag.severity == "low"


def test_r5_is_medium_with_one_warning_sign_after_a_strange_login() -> None:
    victim = account("acc_01")
    f = Feed(profiles=(victim,))
    f.login(0, "acc_01", "dev_fp_stranger", "10.12.0.9", country="NG")
    f.withdraw(22, "acc_01", 500, "crypto_fp_new", method="crypto")

    assert [flag.severity for flag in f.raised("R5")] == ["medium"]


def test_r5_counts_a_destination_used_before_as_known() -> None:
    who = account("acc_01")
    f = Feed(profiles=(who,))
    f.deposit(1, "acc_01", 100, instrument="wallet_fp_used", method="ewallet")
    f.login(30, "acc_01", who.devices[0], "10.3.0.9", country="FR")
    f.withdraw(50, "acc_01", 50, "wallet_fp_used", method="ewallet")

    assert [flag.severity for flag in f.raised("R5")] == ["low"]


def test_r5_ignores_withdrawals_after_ordinary_logins_or_long_after_a_strange_one() -> None:
    who = account("acc_01")
    f = Feed(profiles=(who,))
    f.login(0, "acc_01", who.devices[0], who.home_ip)
    f.withdraw(20, "acc_01", 50, "crypto_fp_new", method="crypto")
    f.login(30, "acc_01", "dev_fp_stranger", "10.12.0.9", country="NG")
    f.withdraw(151, "acc_01", 50, "crypto_fp_new2", method="crypto")

    assert f.raised("R5") == []


def test_r5_treats_a_new_accounts_own_signup_device_as_familiar() -> None:
    f = Feed()
    f.opened(0, "acc_70", "dev_fp_new", "10.4.0.1", country="DE")
    f.login(40, "acc_70", "dev_fp_new", "10.4.0.1", country="DE")
    f.withdraw(60, "acc_70", 50, "card_fp_aaaa01")

    assert f.raised("R5") == []


# --- deduplication and the flag itself ---


def test_a_flag_carries_an_id_the_time_it_was_raised_and_starts_open() -> None:
    f = Feed()
    f.deposit(3, "acc_01", 1000)
    f.withdraw(25, "acc_01", 950, "crypto_fp_b", method="crypto")

    [flag] = f.flags
    assert flag.flag_id.startswith("flg_")
    assert flag.created_at == T0 + timedelta(seconds=25)
    assert flag.status == "open"
    assert flag.supersedes == []


def test_a_repeat_of_the_same_pattern_does_not_raise_a_second_flag() -> None:
    f = Feed()
    f.deposit(3, "acc_01", 1000)
    f.withdraw(25, "acc_01", 600, "crypto_fp_b", method="crypto")
    f.withdraw(26, "acc_01", 600, "crypto_fp_b", method="crypto")

    assert len(f.raised("R1")) == 1
    assert f.detector.suppressed == 1


def test_once_closed_the_same_group_can_be_flagged_again() -> None:
    f = Feed()
    f.deposit(3, "acc_01", 1000)
    f.withdraw(25, "acc_01", 600, "crypto_fp_b", method="crypto")
    [first] = f.raised("R1")

    closed = f.detector.close(first.flag_id)
    f.withdraw(26, "acc_01", 600, "crypto_fp_b", method="crypto")

    assert closed is not None and closed.status == "closed"
    assert f.detector.close(first.flag_id) is None
    assert len(f.raised("R1")) == 2


def test_different_rules_flag_the_same_account_separately() -> None:
    victim = account("acc_01")
    f = Feed(profiles=(victim,))
    f.login(0, "acc_01", "dev_fp_stranger", "10.12.0.9", country="NG")
    f.deposit(2, "acc_01", 1000)
    f.withdraw(22, "acc_01", 950, "crypto_fp_new", method="crypto")

    assert {flag.rule_id for flag in f.flags} == {"R1", "R5"}


def test_superseding_marks_the_old_flag_and_reports_both_changes() -> None:
    f = Feed()
    f.opened(0, "acc_20", "dev_fp_ring", "10.9.0.1")
    f.bonus(3, "acc_20")
    f.opened(8, "acc_21", "dev_fp_ring", "10.9.0.2")  # medium: two, one with a bonus
    [medium] = f.flags
    f.bonus(11, "acc_21")
    f.opened(16, "acc_22", "dev_fp_ring", "10.9.0.3")
    before = len(f.flags)

    changed = f.detector.process(
        new_event(f.ids, "acc_22", T0 + timedelta(seconds=19), BonusCredited(amount=10.0))
    )

    assert before == 1
    assert [(flag.flag_id, flag.status) for flag in changed] == [
        (medium.flag_id, "superseded"),
        (changed[1].flag_id, "open"),
    ]
    assert changed[1].severity == "high"


def test_history_is_trimmed_so_memory_stays_bounded() -> None:
    f = Feed()
    for s in range(0, 3600, 2):
        f.trade(s, f"acc_{s % 50:02d}", 5.0)

    assert f.detector.history.size() < 400


def test_rule_windows_come_from_config() -> None:
    f = Feed(config=DetectionConfig(r1_window_s=10))
    f.deposit(3, "acc_01", 1000)
    f.withdraw(25, "acc_01", 950, "crypto_fp_b", method="crypto")

    assert f.raised("R1") == []


def test_r5_compares_a_new_account_with_its_profile_once_it_is_known() -> None:
    newcomer = account("acc_71", devices=("dev_fp_phone", "dev_fp_laptop"), country="DE")
    unknown, known = Feed(), Feed()
    known.detector.know([newcomer])
    for f in (unknown, known):
        f.opened(0, "acc_71", "dev_fp_phone", "10.4.0.1", country="DE")
        f.login(40, "acc_71", "dev_fp_laptop", "10.4.0.1", country="DE")
        f.withdraw(60, "acc_71", 50, HOME_CARD.fingerprint)

    assert len(unknown.raised("R5")) == 1  # the second device looks strange without a profile
    assert known.raised("R5") == []
