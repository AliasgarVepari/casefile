"""Innocent behaviour that resembles fraud (brief, section 6). These measure false alarms: a
good investigator flags them and then clears them."""

from app.domain.accounts import BehaviourProfile as P
from app.simulator.population import COUNTRIES
from app.simulator.scenarios.script import Script


def lucky_winner(s: Script) -> None:
    """D1: deposits, trades heavily, withdraws to the same method soon after. Whether the
    trades actually win depends on the market, so the account is one with money behind it."""
    rng, u = s.rng, s.rng.uniform
    who = s.existing(profiles=(P.ACTIVE, P.HIGH_ROLLER), min_balance=1_000)
    state = s.state(who)
    instrument = rng.choice(state.account.instruments)
    ceiling = max(200, min(2_000, int(state.balance / 1.5) // 50 * 50))
    amount = float(rng.randrange(200, ceiling + 1, 50))
    s.login(0, who)
    s.deposit(u(2, 4), who, instrument, amount)
    at = u(5, 7)
    for _ in range(rng.randint(6, 8)):
        s.trade(at, who, stake=round(amount * u(0.1, 0.18)), duration_s=u(5, 7))
        at += u(1.2, 2.2)
    share = u(0.9, 1.0)
    s.withdraw(u(30.5, 34), who, instrument, lambda st: round(st.balance * share, 2))


def household(s: Script) -> None:
    """D2: two people in one home share a device and connection. The second signs up without
    a bonus, and they trade independently."""
    rng, u = s.rng, s.rng.uniform
    first = s.existing(profiles=(P.CASUAL, P.ACTIVE), min_balance=50)
    account = s.state(first).account
    device = account.devices[0]
    joined = u(3, 6)
    partner = s.new_account(
        joined, devices=(device,), home_ip=account.home_ip, country=account.country
    )
    second = partner.account_id
    s.login(0, first, device_fp=device)
    if s.state(first).balance < 50:
        s.deposit(u(1, 2), first, account.instruments[0], float(rng.randrange(50, 201, 10)))
    s.signup(joined, partner, device_fp=device, ip=account.home_ip)
    funded = joined + u(3, 6)
    s.deposit(funded, second, partner.instruments[0], float(rng.randrange(20, 201, 10)))

    # Different symbols where possible and stakes from different ranges: nothing mirrors.
    theirs: list[str | None] = []

    def pick_first() -> str | None:
        theirs.append(s.any_symbol())
        return theirs[-1]

    def pick_second() -> str | None:
        symbols = sorted(s.actions.prices.symbols())
        others = [x for x in symbols if x not in theirs] or symbols
        return rng.choice(others) if others else None

    times = sorted(u(6, 20) for _ in range(rng.randint(1, 2))) + [u(20, 28)]
    for at in times:
        s.trade(at, first, stake=float(rng.randint(5, 40)), duration_s=u(5, 8), symbol=pick_first)
    for _ in range(rng.randint(2, 3)):
        stake = rng.choice((1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5))
        s.trade(u(funded + 1, 32), second, stake=stake, duration_s=u(5, 8), symbol=pick_second)


def traveller(s: Script) -> None:
    """D3: logs in from another country on their own device, changes nothing, and withdraws
    to a destination they have used before."""
    rng, u = s.rng, s.rng.uniform
    who = s.existing(min_balance=100)
    state = s.state(who)
    account = state.account
    country = rng.choice([c for c in COUNTRIES if c != account.country])
    s.login(
        0,
        who,
        device_fp=rng.choice(account.devices),
        ip=s.factory.address(country),
        country=country,
    )
    on_file = {i.fingerprint: i for i in account.instruments}
    destination = on_file.get(state.last_deposit_fp or "", account.instruments[0])
    if state.balance < 100:
        s.deposit(u(2, 4), who, destination, float(rng.randrange(100, 301, 50)))
    for _ in range(rng.randint(1, 3)):
        s.trade(u(5, 14), who, stake=float(rng.randint(2, 30)), duration_s=u(5, 7))
    share = u(0.3, 0.7)
    s.withdraw(u(20, 30), who, destination, lambda st: round(st.balance * share, 2))


def fumbled_card(s: Script) -> None:
    """D4: three failed deposits with the same card, then it goes through."""
    rng, u = s.rng, s.rng.uniform
    who = s.existing(needs=lambda a: any(i.method == "card" for i in a.instruments))
    card = next(i for i in s.state(who).account.instruments if i.method == "card")
    s.login(0, who)
    amount = float(rng.randrange(20, 301, 10))
    at = u(3, 5)
    for _ in range(3):
        reason = rng.choices(("authentication_failed", "issuer_declined"), (3, 1))[0]
        s.deposit(at, who, card, amount, failure_reason=reason)
        at += u(5.5, 8)
    s.deposit(at, who, card, amount if rng.random() < 0.6 else float(max(10, amount // 2)))
    s.trade(at + u(2, 4), who, stake=float(rng.randint(2, 15)), duration_s=u(5, 7))
