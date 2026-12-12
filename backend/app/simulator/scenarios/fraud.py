"""The five fraud patterns (brief, section 6). Timings are compressed to 20 to 40 seconds so a
visitor can watch one happen; in production these would play out over hours or days."""

from app.domain.accounts import BehaviourProfile as P
from app.domain.events import Direction
from app.simulator.population import COUNTRIES
from app.simulator.scenarios.script import Script

SIGNUP_BONUS = 10.0
_OPPOSITE: dict[Direction, Direction] = {"up": "down", "down": "up"}


def low_trade_cashout(s: Script) -> None:
    """F1: deposit by one method, almost no trading, withdraw to a different method soon after."""
    rng, u = s.rng, s.rng.uniform
    pay_in = s.factory.instrument(rng.choice(("card", "ewallet")))
    pay_out = s.factory.instrument(
        rng.choice([m for m in ("crypto", "ewallet", "bank_transfer") if m != pay_in.method])
    )
    account = s.new_account(0, instruments=(pay_in, pay_out), profile=P.CASUAL)
    who = account.account_id
    s.signup(0, account)
    if rng.random() < 0.5:
        s.bonus(u(1.5, 3), who, SIGNUP_BONUS)
    amount = float(rng.randrange(500, 3001, 50))
    s.deposit(u(3, 6), who, pay_in, amount)
    for _ in range(rng.randint(0, 2)):  # a token trade or two, to look like a customer
        s.trade(u(8, 15), who, stake=round(amount * u(0.005, 0.02)), duration_s=u(5, 7))
    share = u(0.92, 1.0)
    s.withdraw(u(24, 32), who, pay_out, lambda state: round(state.balance * share, 2))


def bonus_abuse_ring(s: Script) -> None:
    """F2: three or more new accounts sharing a device or a payment instrument, each collecting
    a signup bonus."""
    rng, u = s.rng, s.rng.uniform
    size = rng.randint(3, 5)
    link = rng.choice(("device", "instrument"))
    shared: dict[str, object] = {}
    if link == "device":
        country = rng.choice(COUNTRIES)
        shared = {"devices": (s.factory.fingerprint("dev"),), "country": country}
        if rng.random() < 0.5:  # same device, and sometimes the same connection too
            shared["home_ip"] = s.factory.address(country)
    card = s.factory.instrument("card")
    if link == "instrument":
        shared = {"instruments": (card,)}
    gap = u(18, 28) / (size - 1)
    for i in range(size):
        at = i * gap + (u(-0.5, 0.5) if i else 0.0)
        account = s.new_account(at, profile=P.CASUAL, **shared)
        s.signup(at, account)
        if link == "instrument":
            s.deposit(at + u(1, 2), account.account_id, card, float(rng.randrange(10, 31, 5)))
        s.bonus(at + u(2.5, 4), account.account_id, SIGNUP_BONUS)


def mirror_trading(s: Script) -> None:
    """F3: two accounts repeatedly opening opposite positions on the same symbol with the same
    stake within two seconds, so whatever the market does, money moves from one to the other."""
    rng, u = s.rng, s.rng.uniform
    pair = [s.existing(profiles=(P.ACTIVE, P.HIGH_ROLLER), min_balance=300) for _ in range(2)]
    rounds = rng.randint(4, 5)
    stakes = [float(rng.randrange(20, 151, 5)) for _ in range(rounds)]
    s.login(0, pair[0])
    s.login(u(0.5, 2.5), pair[1])
    for who in pair:  # each side must be able to lose every round
        short = sum(stakes) + 10 - s.state(who).balance
        if short > 0:
            top_up = float(-(-short // 50) * 50)
            s.deposit(u(3, 3.8), who, s.state(who).account.instruments[0], top_up)
    start, gap = u(4, 5), u(4.5, 6)
    for i, stake in enumerate(stakes):
        at = start + i * gap
        first, second = rng.sample(pair, 2)
        side: Direction = rng.choice(("up", "down"))
        duration = float(rng.randint(5, 8))
        chosen: list[str | None] = []

        def pick(chosen: list[str | None] = chosen) -> str | None:
            chosen.append(s.any_symbol())
            return chosen[-1]

        def same(chosen: list[str | None] = chosen) -> str | None:
            return chosen[-1] if chosen else None

        s.trade(at, first, stake=stake, duration_s=duration, direction=side, symbol=pick)
        s.trade(
            at + u(0.3, 1.8),
            second,
            stake=stake,
            duration_s=duration,
            direction=_OPPOSITE[side],
            symbol=same,
        )


def card_testing(s: Script) -> None:
    """F4: many failed deposits with different cards in a short time, then one that works."""
    rng, u = s.rng, s.rng.uniform
    account = s.new_account(0, instruments=(s.factory.instrument("card"),), profile=P.CASUAL)
    who = account.account_id
    s.signup(0, account)
    attempts = rng.randint(6, 9)
    at, gap = u(2, 4), u(18, 28) / attempts
    for _ in range(attempts):
        reason = rng.choices(
            ("issuer_declined", "authentication_failed", "insufficient_funds"), (6, 3, 1)
        )[0]
        amount = float(rng.choice((1, 2, 5, 10)))
        s.deposit(at, who, s.factory.instrument("card"), amount, failure_reason=reason)
        at += gap * u(0.8, 1.2)
    s.deposit(at + u(0.5, 2), who, s.factory.instrument("card"), float(rng.randrange(10, 51, 5)))


def account_takeover(s: Script) -> None:
    """F5: login from a new device and country, credentials changed, then a withdrawal to a
    destination the account has never used."""
    rng, u = s.rng, s.rng.uniform
    victim = s.existing(profiles=(P.ACTIVE, P.HIGH_ROLLER, P.CASUAL), min_balance=200)
    home = s.state(victim).account.country
    country = rng.choice([c for c in COUNTRIES if c != home])
    s.login(
        0,
        victim,
        device_fp=s.factory.fingerprint("dev"),
        ip=s.factory.address(country),
        country=country,
    )
    at = u(3, 7)
    s.change_credentials(at, victim, rng.choice(("password", "email")))
    if rng.random() < 0.7:
        s.change_credentials(at + u(2, 5), victim, rng.choice(("two_factor", "phone")))
    destination = s.factory.instrument(rng.choice(("crypto", "ewallet")))
    share = u(0.85, 1.0)
    s.withdraw(u(20, 30), victim, destination, lambda state: round(state.balance * share, 2))
