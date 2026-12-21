"""The harder scenarios (levels 2 and 3): each plays like any other scenario, tells the story its
description says, and makes the rules do exactly what its answer says they do."""

import re
from collections import Counter, defaultdict
from typing import get_args

import pytest

from app.domain.cases import Typology
from app.domain.events import PAYLOAD_MODELS, CredentialsChange, Event, EventType, PaymentMethod
from app.domain.flags import Flag, Severity
from app.simulator.population import COUNTRIES, FIRST_NAMES, LAST_NAMES
from app.simulator.scenarios import CATALOGUE, ScenarioUnavailable
from app.simulator.scenarios.levels import LEVELS
from tests.helpers import FakeClock
from tests.test_detection_scenarios import Watched
from tests.test_scenarios import DT, NEEDS_A_SESSION, SPECS, Stage, mirrored_pairs, of_type, seconds

MISGRADED = ("H1", "H2", "H3", "H4", "H5", "H6", "H7", "H8")
UNFLAGGED = ("X1", "X2", "X3", "X4", "X5")
EVERY = MISGRADED + UNFLAGGED
INNOCENT = ("H1", "H2", "H3", "H4")
E = EventType


def play(code: str, seed: int = 1) -> tuple[Stage, list[str], list[Event]]:
    stage = Stage(FakeClock(), seed=seed)
    script, events = stage.play(LEVELS[code])
    return stage, script.account_ids, events


# --- the answers ---


def test_the_levels_describe_every_scenario() -> None:
    assert list(LEVELS) == list(EVERY)
    for code, spec in LEVELS.items():
        assert spec.code == code
        assert spec.name and spec.description and spec.tell
        assert spec.level == (2 if code in MISGRADED else 3)
        assert spec.fraud is (code not in INNOCENT)
        assert (spec.typology == "no_fraud_found") is (code in INNOCENT)
        assert len({g.rule_id for g in spec.expected}) == len(spec.expected)


def test_level_two_is_what_the_rules_misgrade() -> None:
    for code in MISGRADED:
        spec = LEVELS[code]
        assert spec.typology in get_args(Typology)  # nothing the case file cannot name
        severities = [g.severity for g in spec.expected]
        assert severities, code
        if spec.fraud:
            assert Severity.HIGH not in severities, code
        else:
            assert Severity.HIGH in severities, code


def test_level_three_is_fraud_no_rule_catches() -> None:
    for code in UNFLAGGED:
        assert LEVELS[code].fraud
        assert LEVELS[code].expected == ()


def test_none_of_them_is_in_level_1_and_a_new_run_refuses_them(clock: FakeClock) -> None:
    assert not set(LEVELS) & set(CATALOGUE)
    for code in EVERY:
        with pytest.raises(ScenarioUnavailable, match=f"level {LEVELS[code].level}"):
            Stage(clock).director.start(code, clock())


# --- what the rules do with each one ---


def worst(flags: list[Flag]) -> dict[str, Severity]:
    """The most severe flag each rule raised."""
    found: dict[str, Severity] = {}
    for flag in flags:
        if flag.rule_id not in found or flag.severity.rank > found[flag.rule_id].rank:
            found[flag.rule_id] = flag.severity
    return found


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("code", EVERY)
def test_the_rules_do_exactly_what_the_scenario_says(code: str, seed: int) -> None:
    spec = LEVELS[code]
    watched = Watched(spec, seed)

    flags = watched.on_scenario()
    assert worst(flags) == {g.rule_id: g.severity for g in spec.expected}
    assert all(set(f.account_ids) <= watched.accounts for f in flags)


# --- what every scenario must do ---


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("code", EVERY)
def test_a_scenario_plays_out_over_twenty_to_forty_seconds(code: str, seed: int) -> None:
    clock = FakeClock()
    start = clock()
    _, events = Stage(clock, seed=seed).play(LEVELS[code])

    assert events
    assert (events[0].occurred_at - start).total_seconds() < 1
    assert 20 <= (events[-1].occurred_at - start).total_seconds() <= 40


@pytest.mark.parametrize("code", EVERY)
def test_a_scenarios_events_are_on_its_own_accounts(clock: FakeClock, code: str) -> None:
    stage = Stage(clock)
    script, events = stage.play(LEVELS[code])

    assert script.events == events
    assert {e.account_id for e in events} == set(script.account_ids)
    assert all(account_id in stage.world.states for account_id in script.account_ids)


@pytest.mark.parametrize("code", EVERY)
def test_in_a_scenario_nobody_acts_before_logging_in(code: str) -> None:
    _, _, events = play(code)

    logged_in: set[str] = set()
    for event in events:
        if event.type in (E.LOGIN, E.ACCOUNT_OPENED):
            logged_in.add(event.account_id)
        elif event.type in NEEDS_A_SESSION:
            assert event.account_id in logged_in, event


@pytest.mark.parametrize("code", EVERY)
def test_every_scenario_trade_settles_once_after_its_duration(code: str) -> None:
    _, _, events = play(code)

    opened = {e.data.trade_id: e for e in of_type(events, E.TRADE_OPENED)}
    settled = of_type(events, E.TRADE_SETTLED)
    assert Counter(e.data.trade_id for e in settled) == Counter(set(opened))
    for event in settled:
        origin = opened[event.data.trade_id]
        assert event.data.opened_event_id == origin.event_id
        assert event.account_id == origin.account_id
        assert seconds(origin, event) >= origin.data.duration_s


@pytest.mark.parametrize("code", EVERY)
def test_accounts_are_reserved_while_a_scenario_runs_and_released_after(
    clock: FakeClock, code: str
) -> None:
    stage = Stage(clock)
    script = stage.director.start_spec(LEVELS[code], clock())
    assert set(script.account_ids) <= stage.world.reserved

    while not script.finished:
        stage.advance()
        states = [stage.world.states.get(a) for a in script.account_ids]
        assert all(state.balance >= 0 for state in states if state is not None)

    assert not stage.world.reserved
    assert all(stage.world.states[a].session is None for a in script.account_ids)


@pytest.mark.parametrize("code", EVERY)
def test_the_same_seed_replays_the_same_scenario(code: str) -> None:
    first = play(code, seed=3)[2]
    second = play(code, seed=3)[2]
    other = play(code, seed=4)[2]

    assert first == second
    assert [e.payload for e in first] != [e.payload for e in other]


def test_scenarios_that_trade_wait_for_prices(clock: FakeClock) -> None:
    stage = Stage(clock, prices=False)

    waiting = [code for code in EVERY if LEVELS[code].needs_prices]
    assert waiting
    for code in waiting:
        with pytest.raises(ScenarioUnavailable):
            stage.director.start_spec(LEVELS[code], clock())
    assert not stage.world.reserved


@pytest.mark.parametrize("code", EVERY)
def test_scenarios_that_do_not_wait_for_prices_do_not_trade(code: str) -> None:
    _, _, events = play(code)

    assert LEVELS[code].needs_prices or not of_type(events, E.TRADE_OPENED)


def test_they_reuse_no_account_another_scenario_is_using(clock: FakeClock) -> None:
    from app.simulator.scenarios import ScenarioConfig

    stage = Stage(clock, config=ScenarioConfig(random_per_hour=0, max_active=99))

    scripts = [stage.director.start(code, clock()) for code in CATALOGUE]
    scripts += [stage.director.start_spec(LEVELS[code], clock()) for code in EVERY]

    accounts = [a for s in scripts for a in s.account_ids]
    assert len(accounts) == len(set(accounts))


# --- nothing gives a scenario away ---

_NAMES = {f"{first} {last}" for first in FIRST_NAMES for last in LAST_NAMES}
_PREFIX = {"card": "card", "ewallet": "wallet", "bank_transfer": "bank", "crypto": "crypto"}
_ID = "[0-9A-HJKMNP-TV-Z]{16}"


def _instrument(payload: dict, field: str) -> bool:
    pattern = f"{_PREFIX[payload['method']]}_fp_[0-9a-f]{{6}}"
    return re.fullmatch(pattern, payload[field]) is not None


# Every field an event can carry, and what an ordinary event has in it: a number, an opaque ID
# from the shared generators, or a word ordinary traffic uses too.
ORDINARY = {
    "display_name": lambda v, p: v in _NAMES,
    "country": lambda v, p: v in COUNTRIES,
    "device_fp": lambda v, p: re.fullmatch("dev_fp_[0-9a-f]{6}", v) is not None,
    "ip": lambda v, p: re.fullmatch(r"10\.\d{1,2}\.\d{1,3}\.\d{1,3}", v) is not None,
    "changed": lambda v, p: v in get_args(CredentialsChange),
    "amount": lambda v, p: isinstance(v, float) and v > 0,
    "currency": lambda v, p: v == "USD",
    "method": lambda v, p: v in get_args(PaymentMethod),
    "instrument_fp": lambda v, p: _instrument(p, "instrument_fp"),
    "destination_fp": lambda v, p: _instrument(p, "destination_fp"),
    "status": lambda v, p: v in ("succeeded", "failed", "pending"),
    "failure_reason": lambda v, p: (
        v in ("insufficient_funds", "issuer_declined", "authentication_failed")
        if p["status"] == "failed"
        else v is None
    ),
    "bonus_type": lambda v, p: v == "signup",
    "trade_id": lambda v, p: re.fullmatch(f"trd_{_ID}", v) is not None,
    "opened_event_id": lambda v, p: re.fullmatch(f"evt_{_ID}", v) is not None,
    "symbol": lambda v, p: v in {spec.symbol for spec in SPECS},
    "direction": lambda v, p: v in ("up", "down"),
    "stake": lambda v, p: isinstance(v, float) and v > 0,
    "entry_quote": lambda v, p: isinstance(v, float),
    "exit_quote": lambda v, p: isinstance(v, float),
    "duration_s": lambda v, p: isinstance(v, float) and 5 <= v <= 15,
    "payout": lambda v, p: isinstance(v, float) and v >= 0,
}


def unusual(event: Event) -> list[str]:
    """Whatever in an event is not a number, an opaque ID or a word ordinary traffic uses."""
    found = []
    if set(event.model_dump()) != {"event_id", "type", "account_id", "occurred_at", "payload"}:
        found.append("envelope")
    if not re.fullmatch(f"evt_{_ID}", event.event_id):
        found.append("event_id")
    if not re.fullmatch(r"acc_\d{6}", event.account_id):
        found.append("account_id")
    if set(event.payload) != set(PAYLOAD_MODELS[event.type].model_fields):
        found.append("fields")
    found += [
        field
        for field, value in event.payload.items()
        if field not in ORDINARY or not ORDINARY[field](value, event.payload)
    ]
    if event.type is E.BONUS_CREDITED and event.payload["amount"] != 10.0:
        found.append("bonus")
    return found


def test_the_marker_check_passes_ordinary_traffic_and_covers_every_field() -> None:
    stage = Stage(FakeClock(), seed=5, traffic=True)
    for _ in range(round(600 / DT)):
        stage.advance()

    assert {e.type for e in stage.background} == set(EventType)
    assert [(e.type, unusual(e)) for e in stage.background if unusual(e)] == []
    assert set(ORDINARY) == {f for model in PAYLOAD_MODELS.values() for f in model.model_fields}


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("code", EVERY)
def test_a_scenarios_events_carry_no_marker(code: str, seed: int) -> None:
    stage, _, events = play(code, seed)

    assert [(e.type, unusual(e)) for e in events if unusual(e)] == []
    # The scenario's own words appear nowhere, not even in an ID.
    spec = LEVELS[code]
    text = " ".join(e.model_dump_json() for e in events).lower()
    assert spec.name.lower() not in text
    assert spec.typology not in text
    assert not any(word in text for word in ("scenario", "fraud", "level", "innocent", "scn_"))


# --- what makes each one what it is ---


def on_file(stage: Stage, account_id: str) -> set[str]:
    return {i.fingerprint for i in stage.world.states[account_id].account.instruments}


def test_h1_a_holiday_on_a_new_phone_has_every_sign_of_a_takeover() -> None:
    for seed in range(5):
        stage, [who], events = play("H1", seed)

        account = stage.world.states[who].account
        [login] = of_type(events, E.LOGIN)
        assert login is events[0]
        assert login.data.country != account.country
        assert login.data.device_fp not in account.devices
        changes = of_type(events, E.CREDENTIALS_CHANGED)
        assert changes
        [withdrawal] = of_type(events, E.WITHDRAWAL_REQUESTED)
        assert withdrawal.occurred_at > changes[-1].occurred_at
        assert withdrawal.data.destination_fp not in on_file(stage, who)
        # What tells it from a takeover: sign-in was moved to the new phone, the password and
        # email were left alone, most of the money stayed, and the customer carried on trading.
        assert {c.data.changed for c in changes} <= {"two_factor", "phone"}
        assert withdrawal.data.amount < stage.world.states[who].balance
        opened = of_type(events, E.TRADE_OPENED)
        assert [t for t in opened if t.occurred_at < withdrawal.occurred_at]
        assert [t for t in opened if t.occurred_at > withdrawal.occurred_at]
        assert not of_type(events, E.DEPOSIT_ATTEMPT)


def test_h2_a_family_signs_up_on_one_device_and_each_takes_the_bonus() -> None:
    for seed in range(5):
        _, accounts, events = play("H2", seed)

        opened = of_type(events, E.ACCOUNT_OPENED)
        assert [e.account_id for e in opened] == accounts and len(accounts) == 3
        assert len({(e.data.device_fp, e.data.ip, e.data.country) for e in opened}) == 1
        bonuses = Counter(e.account_id for e in of_type(events, E.BONUS_CREDITED))
        assert bonuses == Counter(dict.fromkeys(accounts, 1))
        # What tells it from a ring: each pays in with a card of their own and trades for
        # themselves, and nobody takes money out.
        deposits = of_type(events, E.DEPOSIT_ATTEMPT)
        assert all(d.data.status == "succeeded" for d in deposits)
        assert {d.account_id for d in deposits} == set(accounts)
        assert len({d.data.instrument_fp for d in deposits}) == 3
        assert all(d.data.amount >= 50 for d in deposits)
        trades = of_type(events, E.TRADE_OPENED)
        assert {t.account_id for t in trades} == set(accounts)
        assert mirrored_pairs(trades) == []
        assert not of_type(events, E.WITHDRAWAL_REQUESTED)


def test_h3_a_bank_declines_three_cards_before_a_wallet_works() -> None:
    for seed in range(5):
        stage, [who], events = play("H3", seed)

        assert stage.world.states[who].account.signed_up_at < events[0].occurred_at
        assert events[0].type is E.LOGIN
        deposits = of_type(events, E.DEPOSIT_ATTEMPT)
        assert [d.data.status for d in deposits] == ["failed"] * 3 + ["succeeded"]
        failed = deposits[:3]
        assert len({d.data.instrument_fp for d in failed}) == 3
        assert all(d.data.method == "card" for d in failed)
        assert failed[0].data.instrument_fp in on_file(stage, who)
        # What tells it from card testing: a real amount, the same every time, refused by the
        # bank each time, at the pace of someone typing; then the customer trades.
        assert len({d.data.amount for d in deposits}) == 1
        assert deposits[0].data.amount >= 50
        assert {d.data.failure_reason for d in failed} == {"issuer_declined"}
        assert all(seconds(a, b) >= 4 for a, b in zip(deposits, deposits[1:], strict=False))
        assert deposits[-1].data.method != "card"
        trades = of_type(events, E.TRADE_OPENED)
        assert trades and trades[0].occurred_at > deposits[-1].occurred_at


def test_h4_a_mistyped_deposit_is_sent_back_by_another_method() -> None:
    for seed in range(5):
        stage, [who], events = play("H4", seed)

        assert stage.world.states[who].account.signed_up_at < events[0].occurred_at
        [deposit] = of_type(events, E.DEPOSIT_ATTEMPT)
        [withdrawal] = of_type(events, E.WITHDRAWAL_REQUESTED)
        assert deposit.data.status == "succeeded"
        assert withdrawal.data.method != deposit.data.method
        before = [
            t for t in of_type(events, E.TRADE_OPENED) if t.occurred_at < withdrawal.occurred_at
        ]
        assert sum(t.data.stake for t in before) <= 0.1 * deposit.data.amount
        assert seconds(deposit, withdrawal) <= 30
        # What tells it from a cash-out: both instruments were on file already, exactly nine
        # tenths go back (one zero too many), and the customer then trades with the rest.
        assert {deposit.data.instrument_fp, withdrawal.data.destination_fp} <= on_file(stage, who)
        assert withdrawal.data.amount == pytest.approx(0.9 * deposit.data.amount)
        after = [
            t for t in of_type(events, E.TRADE_OPENED) if t.occurred_at > withdrawal.occurred_at
        ]
        assert len(after) >= 2


def test_h5_one_stolen_card_is_tested_until_it_works() -> None:
    for seed in range(5):
        _, [who], events = play("H5", seed)

        assert events[0].type is E.ACCOUNT_OPENED
        deposits = of_type(events, E.DEPOSIT_ATTEMPT)
        failed = [d for d in deposits if d.data.status == "failed"]
        succeeded = [d for d in deposits if d.data.status == "succeeded"]
        assert len({d.data.instrument_fp for d in deposits}) == 1  # one card: graded low
        assert len(failed) >= 4 and deposits[: len(failed)] == failed
        # What tells it from a fumbled card: a brand-new account, tiny amounts that keep
        # changing, a large deposit the moment the card works, and no trading at all.
        assert all(d.data.amount <= 5 for d in failed)
        assert len({d.data.amount for d in failed}) > 1
        assert len(succeeded) == 2
        assert succeeded[0].data.amount <= 5
        assert succeeded[1].data.amount >= 300
        assert seconds(succeeded[0], succeeded[1]) <= 5
        assert not of_type(events, E.TRADE_OPENED, E.WITHDRAWAL_REQUESTED)


def test_h6_a_takeover_plants_its_own_wallet_before_emptying_the_account() -> None:
    for seed in range(5):
        stage, [who], events = play("H6", seed)

        account = stage.world.states[who].account
        [login] = of_type(events, E.LOGIN)
        assert login is events[0]
        assert login.data.device_fp not in account.devices
        assert login.data.ip != account.home_ip
        assert login.data.country == account.country  # nothing foreign about it
        assert not of_type(events, E.CREDENTIALS_CHANGED)  # nothing changed either
        [deposit] = of_type(events, E.DEPOSIT_ATTEMPT)
        [withdrawal] = of_type(events, E.WITHDRAWAL_REQUESTED)
        # The destination has been "used before", but only for a token deposit seconds earlier.
        assert deposit.data.status == "succeeded" and deposit.data.amount <= 25
        assert deposit.data.instrument_fp == withdrawal.data.destination_fp
        assert deposit.data.instrument_fp not in on_file(stage, who)
        assert seconds(deposit, withdrawal) <= 30
        # One throwaway trade, larger than the deposit, so it does not read as a cash-out.
        [trade] = of_type(events, E.TRADE_OPENED)
        assert deposit.occurred_at < trade.occurred_at < withdrawal.occurred_at
        assert trade.data.stake >= deposit.data.amount
        left = stage.world.states[who].balance
        assert withdrawal.data.amount >= 9 * left  # at least nine tenths went


def test_h7_someone_elses_card_pays_in_and_the_customers_own_card_is_paid_out() -> None:
    for seed in range(5):
        stage, [who], events = play("H7", seed)

        assert stage.world.states[who].account.signed_up_at < events[0].occurred_at
        [deposit] = of_type(events, E.DEPOSIT_ATTEMPT)
        [withdrawal] = of_type(events, E.WITHDRAWAL_REQUESTED)
        # Same method in and out, which is all the rule compares; but not the same card.
        assert deposit.data.method == withdrawal.data.method == "card"
        assert deposit.data.instrument_fp != withdrawal.data.destination_fp
        assert deposit.data.instrument_fp not in on_file(stage, who)
        assert withdrawal.data.destination_fp in on_file(stage, who)
        assert withdrawal.data.amount >= 0.5 * deposit.data.amount
        assert seconds(deposit, withdrawal) <= 30
        # Enough trading to look like a customer: more than a token, far less than the deposit.
        trades = of_type(events, E.TRADE_OPENED)
        assert len(trades) >= 3
        assert all(deposit.occurred_at < t.occurred_at < withdrawal.occurred_at for t in trades)
        turnover = sum(t.data.stake for t in trades) / deposit.data.amount
        assert 0.15 <= turnover <= 0.45


def test_h8_a_mirror_pair_looks_like_a_household_and_slips_past_the_mirror_rule() -> None:
    for seed in range(5):
        _, accounts, events = play("H8", seed)

        assert len(accounts) == 2
        arrivals = of_type(events, E.LOGIN, E.ACCOUNT_OPENED)
        assert [e.type for e in arrivals] == [E.LOGIN, E.ACCOUNT_OPENED]
        assert len({(e.data.device_fp, e.data.ip) for e in arrivals}) == 1
        assert not of_type(events, E.BONUS_CREDITED)  # as in a household: graded low
        opened = of_type(events, E.TRADE_OPENED)
        assert mirrored_pairs(opened) == []  # nothing the mirror rule would pair
        # But every trade is followed by its opposite: the other account, the same symbol, a
        # few seconds later, nearly the same stake.
        assert len(opened) >= 6 and len(opened) % 2 == 0
        for a, b in zip(opened[::2], opened[1::2], strict=True):
            assert {a.account_id, b.account_id} == set(accounts)
            assert a.data.symbol == b.data.symbol
            assert a.data.direction != b.data.direction
            assert 2.2 < seconds(a, b) <= 4.5
            assert a.data.stake != b.data.stake
            assert abs(a.data.stake - b.data.stake) <= 0.15 * a.data.stake


def test_x1_a_ring_hedges_every_position_with_uneven_stakes_seconds_apart() -> None:
    sizes = set()
    for seed in range(8):
        stage, accounts, events = play("X1", seed)

        sizes.add(len(accounts))
        assert len(accounts) >= 3
        logins = of_type(events, E.LOGIN)
        assert {e.account_id for e in logins} == set(accounts)
        assert len({e.data.device_fp for e in logins}) == len(accounts)
        assert len({e.data.ip for e in logins}) == len(accounts)
        opened = of_type(events, E.TRADE_OPENED)
        assert {t.account_id for t in opened} == set(accounts)
        assert mirrored_pairs(opened) == []
        assert all(seconds(a, b) > 2.2 for a, b in zip(opened, opened[1:], strict=False))
        # Each round: one symbol, everyone in, the two sides nearly equal, one expiry.
        rounds = [opened[i : i + len(accounts)] for i in range(0, len(opened), len(accounts))]
        assert len(rounds) >= 2
        settled = {e.data.opened_event_id: e for e in of_type(events, E.TRADE_SETTLED)}
        for trades in rounds:
            assert {t.account_id for t in trades} == set(accounts)
            assert len({t.data.symbol for t in trades}) == 1
            assert len({t.data.stake for t in trades}) == len(trades)
            sides = defaultdict(float)
            for t in trades:
                sides[t.data.direction] += t.data.stake
            assert set(sides) == {"up", "down"}
            assert abs(sides["up"] - sides["down"]) <= 0.1 * max(sides.values())
            ends = [settled[t.event_id].occurred_at for t in trades]
            assert (max(ends) - min(ends)).total_seconds() <= 0.5
        assert not of_type(events, E.WITHDRAWAL_REQUESTED, E.ACCOUNT_OPENED, E.BONUS_CREDITED)
    assert sizes == {3, 4}


def test_x2_a_cash_out_leaves_in_pieces_each_under_half_the_deposit() -> None:
    for seed in range(5):
        _, [who], events = play("X2", seed)

        assert events[0].type is E.ACCOUNT_OPENED
        [deposit] = of_type(events, E.DEPOSIT_ATTEMPT)
        assert deposit.data.status == "succeeded"
        withdrawals = of_type(events, E.WITHDRAWAL_REQUESTED)
        assert len(withdrawals) >= 3
        assert all(w.data.amount < 0.45 * deposit.data.amount for w in withdrawals)
        assert sum(w.data.amount for w in withdrawals) >= 0.85 * deposit.data.amount
        assert len({w.data.destination_fp for w in withdrawals}) == 1
        assert withdrawals[0].data.method != deposit.data.method
        assert seconds(deposit, withdrawals[-1]) <= 40
        stakes = [t.data.stake for t in of_type(events, E.TRADE_OPENED)]
        assert sum(stakes) <= 0.05 * deposit.data.amount


def test_x3_long_standing_accounts_with_nothing_in_common_pay_out_to_one_wallet() -> None:
    sizes = set()
    for seed in range(8):
        stage, accounts, events = play("X3", seed)

        sizes.add(len(accounts))
        assert len(accounts) >= 3
        logins = of_type(events, E.LOGIN)
        for login in logins:  # each from its own usual device, at home
            account = stage.world.states[login.account_id].account
            assert login.data.device_fp in account.devices
            assert (login.data.ip, login.data.country) == (account.home_ip, account.country)
            assert account.signed_up_at < events[0].occurred_at
        assert {e.account_id for e in logins} == set(accounts)
        withdrawals = of_type(events, E.WITHDRAWAL_REQUESTED)
        assert Counter(w.account_id for w in withdrawals) == Counter(dict.fromkeys(accounts, 1))
        [destination] = {w.data.destination_fp for w in withdrawals}
        assert all(destination not in on_file(stage, a) for a in accounts)
        assert seconds(withdrawals[0], withdrawals[-1]) <= 20
        assert all(w.data.amount >= 100 for w in withdrawals)
        assert not of_type(events, E.DEPOSIT_ATTEMPT, E.ACCOUNT_OPENED, E.CREDENTIALS_CHANGED)
    assert sizes == {3, 4}


def test_x4_a_takeover_on_a_copy_of_the_victims_own_device() -> None:
    for seed in range(5):
        stage, [who], events = play("X4", seed)

        account = stage.world.states[who].account
        [login] = of_type(events, E.LOGIN)
        assert login is events[0]
        # Nothing the takeover rule looks for: a known device, the home country.
        assert login.data.device_fp in account.devices
        assert login.data.country == account.country
        assert login.data.ip != account.home_ip  # the one trace of someone else
        changes = of_type(events, E.CREDENTIALS_CHANGED)
        assert changes and changes[0].data.changed in ("password", "email")
        used = (login.data.device_fp, login.data.ip)
        assert all((c.data.device_fp, c.data.ip) == used for c in changes)
        [withdrawal] = of_type(events, E.WITHDRAWAL_REQUESTED)
        assert withdrawal.occurred_at > changes[-1].occurred_at
        assert withdrawal.data.destination_fp not in on_file(stage, who)
        assert withdrawal.data.amount >= 5 * stage.world.states[who].balance
        assert not of_type(events, E.DEPOSIT_ATTEMPT, E.TRADE_OPENED)


def test_x5_cards_are_tested_two_failures_at_a_time_across_new_accounts() -> None:
    sizes = set()
    for seed in range(8):
        _, accounts, events = play("X5", seed)

        sizes.add(len(accounts))
        opened = of_type(events, E.ACCOUNT_OPENED)
        assert [e.account_id for e in opened] == accounts and len(accounts) >= 3
        assert len({e.data.device_fp for e in opened}) == len(accounts)
        assert len({e.data.ip for e in opened}) == len(accounts)
        assert len({e.data.country for e in opened}) == 1
        deposits = of_type(events, E.DEPOSIT_ATTEMPT)
        # No card is tried twice, on any account.
        assert len({d.data.instrument_fp for d in deposits}) == len(deposits)
        assert all(d.data.method == "card" and d.data.amount <= 10 for d in deposits)
        for account_id in accounts:
            mine = [d.data.status for d in deposits if d.account_id == account_id]
            assert mine[:2] == ["failed", "failed"]  # never the three the rule waits for
            assert mine[2:] in ([], ["succeeded"])
        assert sum(d.data.status == "failed" for d in deposits) >= 6
        assert any(d.data.status == "succeeded" for d in deposits)
        assert not of_type(events, E.TRADE_OPENED, E.WITHDRAWAL_REQUESTED, E.BONUS_CREDITED)
    assert sizes == {3, 4}
