"""Level 2: what the rules grade wrongly. Four innocent customers a rule grades high (H1 to H4),
then four frauds a rule grades low (H5 to H8).

Each differs from the level 1 scenario it resembles in ways an investigator can find in the
events; the scenario's `tell` in `levels.py` says how. Timings are compressed like level 1's.
"""

from collections.abc import Callable
from datetime import timedelta

from app.domain.accounts import Account
from app.domain.accounts import BehaviourProfile as P
from app.domain.events import Direction
from app.simulator.population import COUNTRIES
from app.simulator.scenarios.fraud import SIGNUP_BONUS
from app.simulator.scenarios.script import Script

OPPOSITE: dict[Direction, Direction] = {"up": "down", "down": "up"}
# As far back as the cash-out rule looks from a withdrawal (compressed, like every window).
_QUIET_S = 60.0


def quiet(
    s: Script, *, balance: float = 0.0, also: Callable[[Account], bool] = lambda _: True
) -> Callable[[Account], bool]:
    """For `Script.existing`: accounts holding at least `balance` that have not deposited in the
    last minute. What the rules make of the scenario then depends on the scenario alone, not on
    what the customer happened to do just before it."""
    since = s.start - timedelta(seconds=_QUIET_S)

    def fits(account: Account) -> bool:
        state = s.state(account.account_id)
        rested = state.last_deposit_at is None or state.last_deposit_at <= since
        return rested and state.balance >= balance and also(account)

    return fits


def has_card(account: Account) -> bool:
    return any(i.method == "card" for i in account.instruments)


def top_up(short: float) -> float:
    """Enough to cover a shortfall, as the round figure a person would type."""
    return float(-(-short // 50) * 50)


# --- innocent, graded high ---


def holiday_new_phone(s: Script) -> None:
    """H1: abroad, on a phone bought there, the customer moves two-factor sign-in to it and
    withdraws spending money to a new travel wallet. New device, new country, credentials
    changed, a destination never used: every sign of a takeover."""
    rng, u = s.rng, s.rng.uniform
    who = s.existing(profiles=(P.CASUAL, P.ACTIVE), needs=quiet(s, balance=150))
    account = s.state(who).account
    country = rng.choice([c for c in COUNTRIES if c != account.country])
    s.login(
        0,
        who,
        device_fp=s.factory.fingerprint("dev"),
        ip=s.factory.address(country),
        country=country,
    )
    at = u(3, 6)
    s.change_credentials(at, who, "two_factor")
    if rng.random() < 0.4:  # a local number as well
        s.change_credentials(at + u(2, 4), who, "phone")
    for _ in range(rng.randint(1, 2)):
        s.trade(u(11, 15), who, stake=float(rng.randint(2, 20)), duration_s=u(5, 6))
    wallet = s.factory.instrument("ewallet")
    share = u(0.15, 0.35)
    s.withdraw(u(22, 27), who, wallet, lambda state: round(state.balance * share, 2))
    s.trade(u(28, 33), who, stake=float(rng.randint(2, 20)), duration_s=u(5, 6))


def family_of_three(s: Script) -> None:
    """H2: three people in one home sign up one after another on the family computer, and each
    is given the signup bonus: to the rule, a bonus ring. Each then pays in with an instrument
    of their own and trades for themselves."""
    rng, u = s.rng, s.rng.uniform
    country = rng.choice(COUNTRIES)
    home: dict[str, object] = {
        "devices": (s.factory.fingerprint("dev"),),
        "home_ip": s.factory.address(country),
        "country": country,
    }
    # Stakes from ranges that do not overlap: nothing they do mirrors.
    stakes = [(2, 9), (10, 19), (20, 30)]
    rng.shuffle(stakes)
    at = 0.0
    for low, high in stakes:
        account = s.new_account(at, profile=P.CASUAL, **home)
        who = account.account_id
        s.signup(at, account)
        s.bonus(at + u(1.5, 3.5), who, SIGNUP_BONUS)
        funded = at + u(4, 6)
        s.deposit(funded, who, account.instruments[0], float(rng.randrange(50, 201, 10)))
        for _ in range(rng.randint(1, 2)):
            s.trade(u(funded + 1, 33), who, stake=float(rng.randint(low, high)), duration_s=u(5, 6))
        at += u(6.5, 9)


def bank_declines(s: Script) -> None:
    """H3: the customer's bank refuses payments to trading sites. They try the card on file,
    then two more cards, then give up on cards and pay by e-wallet: three failures on three
    instruments and then a success, the full card-testing pattern."""
    rng, u = s.rng, s.rng.uniform
    who = s.existing(profiles=(P.CASUAL, P.ACTIVE), needs=has_card)
    usual = next(i for i in s.state(who).account.instruments if i.method == "card")
    amount = float(rng.randrange(50, 301, 10))
    s.login(0, who)
    at = u(3, 5)
    for card in (usual, s.factory.instrument("card"), s.factory.instrument("card")):
        s.deposit(at, who, card, amount, failure_reason="issuer_declined")
        at += u(5, 7)
    s.deposit(at, who, s.factory.instrument("ewallet"), amount)
    for _ in range(rng.randint(1, 2)):
        s.trade(at + u(2, 6), who, stake=round(amount * u(0.05, 0.2)), duration_s=u(5, 6))


def mistyped_deposit(s: Script) -> None:
    """H4: one zero too many in the deposit box. The customer notices, and sends the excess
    back by their other payment method, which pays out faster: a deposit, almost no trading, a
    withdrawal by a different method."""
    rng, u = s.rng, s.rng.uniform

    def fits(account: Account) -> bool:
        # A casual customer: small stakes, so trades just before cannot count as real trading
        # against a deposit this size.
        return account.profile is P.CASUAL and len({i.method for i in account.instruments}) > 1

    who = s.existing(needs=quiet(s, also=fits))
    pay_in, pay_out = rng.sample(s.state(who).account.instruments, 2)
    meant = float(rng.randrange(100, 301, 10))
    typed = meant * 10
    s.login(0, who)
    s.deposit(u(2, 4), who, pay_in, typed)
    if rng.random() < 0.5:  # one trade before noticing
        s.trade(u(5, 8), who, stake=round(meant * u(0.05, 0.2)), duration_s=u(5, 6))
    s.withdraw(u(15, 21), who, pay_out, typed - meant)
    for _ in range(rng.randint(2, 3)):
        s.trade(u(23, 33), who, stake=round(meant * u(0.05, 0.2)), duration_s=u(5, 6))


# --- fraud, graded low ---


def one_card_testing(s: Script) -> None:
    """H5: a single stolen card, its security code guessed with tiny payments until one goes
    through; then a large deposit with it. One instrument, so the rule sees a fumbled card."""
    rng, u = s.rng, s.rng.uniform
    card = s.factory.instrument("card")
    account = s.new_account(0, instruments=(card,), profile=P.CASUAL)
    who = account.account_id
    s.signup(0, account)
    attempts = rng.randint(4, 6)
    at, gap = u(3, 5), u(19, 23) / attempts
    for amount in rng.sample((1.0, 1.0, 2.0, 2.0, 5.0, 5.0), attempts):
        reason = rng.choices(("authentication_failed", "issuer_declined"), (4, 1))[0]
        s.deposit(at, who, card, amount, failure_reason=reason)
        at += gap * u(0.8, 1.2)
    at += u(0.5, 2)
    s.deposit(at, who, card, rng.choice((1.0, 2.0, 5.0)))
    s.deposit(at + u(2, 4), who, card, float(rng.randrange(300, 1501, 50)))


def planted_wallet_takeover(s: Script) -> None:
    """H6: someone else logs in from a new device in the victim's own country and changes
    nothing. A token deposit from their wallet makes it a destination "used before"; one trade
    larger than that deposit keeps it from reading as a cash-out; then the balance goes."""
    rng, u = s.rng, s.rng.uniform
    victim = s.existing(profiles=(P.ACTIVE, P.HIGH_ROLLER, P.CASUAL), needs=quiet(s, balance=200))
    country = s.state(victim).account.country
    s.login(0, victim, device_fp=s.factory.fingerprint("dev"), ip=s.factory.address(country))
    wallet = s.factory.instrument(rng.choice(("ewallet", "crypto")))
    token = float(rng.choice((10, 15, 20, 25)))
    s.deposit(u(4, 8), victim, wallet, token)
    s.trade(u(10, 14), victim, stake=token * rng.choice((2, 3)), duration_s=u(5, 6.5))
    share = u(0.92, 1.0)
    s.withdraw(u(22, 30), victim, wallet, lambda state: round(state.balance * share, 2))


def pass_through(s: Script) -> None:
    """H7: an ordinary customer's account is lent out. A card never seen on it pays in, enough
    is traded to look like a customer, and the money leaves to the customer's own card. Card
    in, card out: to the rule, the same method."""
    rng, u = s.rng, s.rng.uniform

    def fits(account: Account) -> bool:
        # Small stakes only: trades just before must not add up to real trading.
        return has_card(account) and account.profile in (P.DORMANT, P.CASUAL)

    who = s.existing(needs=quiet(s, also=fits))
    own = next(i for i in s.state(who).account.instruments if i.method == "card")
    amount = float(rng.randrange(400, 2001, 50))
    s.login(0, who)
    s.deposit(u(2, 4), who, s.factory.instrument("card"), amount)
    for _ in range(rng.randint(3, 4)):
        s.trade(u(6, 16), who, stake=round(amount * u(0.06, 0.1)), duration_s=u(5, 6.5))
    s.withdraw(u(25, 32), who, own, round(amount * u(0.88, 0.97), 2))


def mirror_pair_at_one_address(s: Script) -> None:
    """H8: a second account opened on the first one's device, with no bonus, exactly as in a
    household. The two then take opposite sides of the same trades, but with stakes a few
    percent apart and three seconds between them, so the mirror rule pairs nothing."""
    rng, u = s.rng, s.rng.uniform
    first = s.existing(profiles=(P.CASUAL, P.ACTIVE), min_balance=150)
    account = s.state(first).account
    device = account.devices[0]
    joined = u(2, 4)
    partner = s.new_account(
        joined, devices=(device,), home_ip=account.home_ip, country=account.country
    )
    pair = [first, partner.account_id]
    stakes = [float(rng.randrange(20, 101, 5)) for _ in range(rng.randint(3, 4))]
    needed = 1.15 * sum(stakes) + 10  # each side must be able to lose every round
    s.login(0, first, device_fp=device)
    if needed > s.state(first).balance:
        s.deposit(u(1, 2), first, account.instruments[0], top_up(needed - s.state(first).balance))
    s.signup(joined, partner, device_fp=device, ip=account.home_ip)
    s.deposit(joined + u(1.5, 3), pair[1], partner.instruments[0], top_up(needed))
    start, gap = joined + u(4, 5.5), u(5, 6)
    for i, stake in enumerate(stakes):
        at = start + i * gap
        leader, follower = rng.sample(pair, 2)
        side: Direction = rng.choice(("up", "down"))
        duration = float(rng.randint(5, 7))
        chosen: list[str | None] = []

        def pick(chosen: list[str | None] = chosen) -> str | None:
            chosen.append(s.any_symbol())
            return chosen[-1]

        def same(chosen: list[str | None] = chosen) -> str | None:
            return chosen[-1] if chosen else None

        nearly = float(round(stake * (1 + rng.choice((-1, 1)) * u(0.03, 0.12))))
        s.trade(at, leader, stake=stake, duration_s=duration, direction=side, symbol=pick)
        s.trade(
            at + u(2.5, 3.8),
            follower,
            stake=nearly,
            duration_s=duration,
            direction=OPPOSITE[side],
            symbol=same,
        )
