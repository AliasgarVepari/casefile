"""Level 3: fraud no rule catches (X1 to X5). Each steps around what a rule looks for, and
leaves a pattern in the events that a new rule could look for instead; the scenario's `tell`
in `levels.py` names it. Timings are compressed like level 1's.
"""

import random

from app.domain.accounts import BehaviourProfile as P
from app.domain.events import Direction
from app.simulator.population import COUNTRIES
from app.simulator.scenarios.fraud import SIGNUP_BONUS
from app.simulator.scenarios.misgraded import OPPOSITE, quiet, top_up
from app.simulator.scenarios.script import Script


def _uneven(rng: random.Random, total: float, parts: int) -> list[float]:
    """Whole-dollar stakes that together nearly match `total`, but never exactly, with no two
    alike."""
    while True:
        weights = [rng.uniform(0.6, 1.4) for _ in range(parts)]
        stakes = [float(round(total * weight / sum(weights))) for weight in weights]
        stakes[-1] += rng.choice((-2, -1, 1, 2))
        if len(set(stakes)) == parts and sum(stakes) != total:
            return stakes


def hedging_ring(s: Script) -> None:
    """X1: three or four accounts with nothing linking them split both sides of the same trade:
    one stake against several smaller ones that nearly add up to it, opened seconds apart and
    all ending together. The mirror rule wants two accounts, equal stakes and two seconds."""
    rng, u = s.rng, s.rng.uniform
    size = rng.randint(3, 4)
    ring = [s.existing(profiles=(P.ACTIVE, P.HIGH_ROLLER), min_balance=300) for _ in range(size)]
    # Nine trades or eight; every position of a round ends this long after its first opens.
    rounds, expiry = (3, 13.0) if size == 3 else (2, 15.0)
    plans: list[list[tuple[str, float, Direction]]] = []
    for _ in range(rounds):
        one, *others = rng.sample(ring, size)
        total = float(rng.randrange(40, 201, 10))
        side: Direction = rng.choice(("up", "down"))
        against = zip(others, _uneven(rng, total, size - 1), strict=True)
        plan = [(one, total, side), *((who, stake, OPPOSITE[side]) for who, stake in against)]
        rng.shuffle(plan)
        plans.append(plan)

    arrivals = [0.0, *sorted(u(0.5, 3) for _ in ring[1:])]
    for who, arrived in zip(ring, arrivals, strict=True):
        s.login(arrived, who)
    for who in ring:  # each must be able to lose every round
        staked = sum(stake for plan in plans for member, stake, _ in plan if member == who)
        short = staked + 10 - s.state(who).balance
        if short > 0:
            s.deposit(u(3.5, 4.3), who, s.state(who).account.instruments[0], top_up(short))

    at = u(4.5, 5.5)
    for plan in plans:
        opened = at
        chosen: list[str | None] = []

        def pick(chosen: list[str | None] = chosen) -> str | None:
            chosen.append(s.any_symbol())
            return chosen[-1]

        def same(chosen: list[str | None] = chosen) -> str | None:
            return chosen[-1] if chosen else None

        for who, stake, side in plan:
            s.trade(
                at,
                who,
                stake=stake,
                duration_s=expiry - (at - opened),
                direction=side,
                symbol=pick if at == opened else same,
            )
            at += u(2.4, 3.1)


def structured_cashout(s: Script) -> None:
    """X2: the low-trade cash-out, cut up. A deposit by one method, no trading, and the money
    leaves by another method in three to five withdrawals, each well under half the deposit.
    The cash-out rule weighs one withdrawal at a time."""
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
    amount = float(rng.randrange(600, 3001, 50))
    s.deposit(u(3, 5), who, pay_in, amount)
    pieces = rng.randint(3, 5)
    weights = [u(0.8, 1.2) for _ in range(pieces)]
    leaving = u(0.88, 0.96)
    at, gap = u(11, 14), u(17, 21) / (pieces - 1)
    for weight in weights:
        piece = round(amount * leaving * weight / sum(weights), 2)
        s.withdraw(at, who, pay_out, lambda state, piece=piece: min(piece, state.balance))
        at += gap * u(0.85, 1.15)


def one_wallet(s: Script) -> None:
    """X3: one person runs several long-standing accounts, each with its own device, address
    and cards, and empties them into a single new wallet within seconds. The linked-accounts
    rule only looks at groups with a newly opened account in them."""
    rng, u = s.rng, s.rng.uniform
    size = rng.randint(3, 4)
    members = [
        s.existing(profiles=(P.CASUAL, P.ACTIVE), needs=quiet(s, balance=150)) for _ in range(size)
    ]
    wallet = s.factory.instrument(rng.choice(("ewallet", "crypto")))
    arrivals = [0.0, *sorted(u(1, 12) for _ in members[1:])]
    departures = sorted(u(20, 34) for _ in members)
    for who, arrived, left in zip(members, arrivals, departures, strict=True):
        share = u(0.8, 1.0)
        s.login(arrived, who)
        s.withdraw(left, who, wallet, lambda state, share=share: round(state.balance * share, 2))


def cloned_device_takeover(s: Script) -> None:
    """X4: the takeover of F5, but from a copy of the victim's own device fingerprint, in the
    victim's own country. Credentials are changed and the balance leaves for a new destination;
    the takeover rule never starts, because no login looks unfamiliar to it."""
    rng, u = s.rng, s.rng.uniform
    victim = s.existing(profiles=(P.ACTIVE, P.HIGH_ROLLER, P.CASUAL), needs=quiet(s, balance=200))
    account = s.state(victim).account
    s.login(
        0,
        victim,
        device_fp=rng.choice(account.devices),
        ip=s.factory.address(account.country),
    )
    at = u(3, 7)
    s.change_credentials(at, victim, rng.choice(("password", "email")))
    if rng.random() < 0.7:
        s.change_credentials(at + u(2, 5), victim, rng.choice(("two_factor", "phone")))
    destination = s.factory.instrument(rng.choice(("crypto", "ewallet")))
    share = u(0.85, 1.0)
    s.withdraw(u(20, 30), victim, destination, lambda state: round(state.balance * share, 2))


def scattered_card_testing(s: Script) -> None:
    """X5: stolen cards tested from a string of new accounts, each on its own device and
    address. An account is dropped after two failures, so none reaches the three the
    card-testing rule waits for, and no card is tried twice."""
    rng, u = s.rng, s.rng.uniform
    size = rng.randint(3, 4)
    country = rng.choice(COUNTRIES)
    at = 0.0
    for i in range(size):
        account = s.new_account(
            at, country=country, home_ip=s.factory.address(country), profile=P.CASUAL
        )
        who = account.account_id
        s.signup(at, account)
        tried = at + u(1.5, 3)
        for _ in range(2):
            reason = rng.choices(
                ("issuer_declined", "authentication_failed", "insufficient_funds"), (6, 3, 1)
            )[0]
            amount = float(rng.choice((1, 2, 5)))
            s.deposit(tried, who, s.factory.instrument("card"), amount, failure_reason=reason)
            tried += u(2, 3.5)
        if i == size - 1 or rng.random() < 0.5:  # a card that works
            s.deposit(tried, who, s.factory.instrument("card"), float(rng.choice((1, 2, 5, 10))))
        at += u(7.5, 9.5)
