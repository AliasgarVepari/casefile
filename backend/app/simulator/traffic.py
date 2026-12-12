"""Ordinary customer behaviour: the background every fraud scenario has to be found in."""

import asyncio
import heapq
import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.bus.base import EventBus
from app.bus.topics import ACCOUNTS, EVENTS
from app.domain.accounts import BehaviourProfile
from app.domain.clock import Clock, utcnow
from app.domain.events import CredentialsChange, Event, TradeOpened
from app.domain.ids import IdGenerator
from app.market.prices import PriceBook
from app.simulator.actions import Actions
from app.simulator.world import AccountState, World


@dataclass(frozen=True)
class TrafficConfig:
    # Events per second. The pause between events is drawn uniformly between 1/max and 1/min.
    min_eps: float = 2.0
    max_eps: float = 5.0
    # Time is compressed so a visitor can watch things happen. Real values would be far longer.
    trade_duration_s: tuple[float, float] = (5.0, 15.0)
    session_length_s: tuple[float, float] = (30.0, 120.0)
    bonus_delay_s: tuple[float, float] = (1.0, 4.0)
    payout_multiplier: float = 1.95
    signup_bonus: float = 10.0
    bonus_chance: float = 0.7
    deposit_failure_rate: float = 0.06
    # Ordinary customers deposit to trade: they do not cash out within this long of depositing,
    # except for the occasional one who changes their mind.
    withdrawal_cooldown_s: float = 300.0
    impulsive_withdrawal_chance: float = 0.05
    # Share of accounts logged in at once. While fewer are online, a step has `login_chance`
    # of being someone new logging in rather than someone online doing something.
    online_fraction: float = 0.15
    login_chance: float = 0.5
    # Relative frequency of each action for a logged-in account.
    trade_weight: float = 62
    deposit_weight: float = 15
    withdrawal_weight: float = 8
    credentials_weight: float = 1
    signup_weight: float = 0.5


_ACTIVITY = {
    BehaviourProfile.DORMANT: 0.2,
    BehaviourProfile.CASUAL: 1.0,
    BehaviourProfile.ACTIVE: 3.0,
    BehaviourProfile.HIGH_ROLLER: 3.0,
}
_STAKE = {
    BehaviourProfile.DORMANT: (1, 5),
    BehaviourProfile.CASUAL: (1, 20),
    BehaviourProfile.ACTIVE: (5, 100),
    BehaviourProfile.HIGH_ROLLER: (50, 1_000),
}
_DEPOSIT = {
    BehaviourProfile.DORMANT: (10, 50),
    BehaviourProfile.CASUAL: (10, 200),
    BehaviourProfile.ACTIVE: (50, 1_000),
    BehaviourProfile.HIGH_ROLLER: (500, 10_000),
}
_MIN_STAKE = 1.0
_MIN_WITHDRAWAL = 20.0
_FAILURE_REASONS = ("insufficient_funds", "issuer_declined", "authentication_failed")
_CREDENTIALS: tuple[CredentialsChange, ...] = ("password", "email", "phone", "two_factor")
_ACTIONS = ("trade", "deposit", "withdrawal", "credentials", "signup")


class BackgroundTraffic:
    def __init__(
        self,
        world: World,
        prices: PriceBook,
        bus: EventBus,
        ids: IdGenerator,
        *,
        clock: Clock = utcnow,
        rng: random.Random | None = None,
        config: TrafficConfig | None = None,
    ) -> None:
        self.world = world
        self.config = config or TrafficConfig()
        self._bus = bus
        self._ids = ids
        self._clock = clock
        self._rng = rng or random.Random()
        self.actions = Actions(prices, ids, payout_multiplier=self.config.payout_multiplier)
        # Things that must happen later: (due time, tie-breaker, kind, details).
        self._scheduled: list[tuple[datetime, int, str, Any]] = []
        self._sequence = 0

    @property
    def prices(self) -> PriceBook:
        return self.actions.prices

    @prices.setter
    def prices(self, book: PriceBook) -> None:
        self.actions.prices = book

    async def run(self) -> None:
        while True:
            await asyncio.sleep(self.next_delay())
            event = self.step(self._clock())
            # Announce a new account before its first event, so its profile is known first.
            for account in self.world.drain_new_accounts():
                await self._bus.publish(ACCOUNTS, account)
            if event is not None:
                await self._bus.publish(EVENTS, event)

    def next_delay(self) -> float:
        return self._rng.uniform(1 / self.config.max_eps, 1 / self.config.min_eps)

    def step(self, now: datetime) -> Event | None:
        """Produce the next event. Follow-ups that are due (settlements, bonuses) go first."""
        if self._scheduled and self._scheduled[0][0] <= now:
            _, _, kind, details = heapq.heappop(self._scheduled)
            return self._settle(now, *details) if kind == "settle" else self._bonus(now, details)

        config = self.config
        online, offline = self._who_is_online(now)
        target = max(1, round(config.online_fraction * len(self.world.states)))
        wants_login = len(online) < target and self._rng.random() < config.login_chance
        if offline and (not online or wants_login):
            # Busier profiles come online more often.
            weights = [_ACTIVITY[s.account.profile] for s in offline]
            return self._login(self._rng.choices(offline, weights)[0], now)
        if not online:
            return None
        state = self._rng.choice(online)

        weights = (
            config.trade_weight,
            config.deposit_weight,
            config.withdrawal_weight,
            config.credentials_weight,
            config.signup_weight,
        )
        action = self._rng.choices(_ACTIONS, weights)[0]
        if action == "trade":
            return self._trade(state, now)
        if action == "deposit":
            return self._deposit(state, now)
        if action == "withdrawal":
            return self._withdrawal(state, now)
        if action == "credentials":
            return self._credentials(state, now)
        return self._signup(now)

    def _who_is_online(self, now: datetime) -> tuple[list[AccountState], list[AccountState]]:
        online: list[AccountState] = []
        offline: list[AccountState] = []
        reserved = self.world.reserved
        for state in self.world.states.values():
            if state.account.account_id in reserved:
                continue
            logged_in = state.session is not None and state.session.expires_at > now
            (online if logged_in else offline).append(state)
        return online, offline

    def _schedule(self, due: datetime, kind: str, details: Any) -> None:
        self._sequence += 1
        heapq.heappush(self._scheduled, (due, self._sequence, kind, details))

    def _login(self, state: AccountState, now: datetime) -> Event:
        account = state.account
        return self.actions.login(
            state,
            now,
            device_fp=self._rng.choice(account.devices),
            ip=account.home_ip,
            country=account.country,
            length_s=self._rng.uniform(*self.config.session_length_s),
        )

    def _trade(self, state: AccountState, now: datetime) -> Event | None:
        symbols = self.prices.symbols()
        if not symbols:
            return None
        if state.balance < _MIN_STAKE:
            return self._deposit(state, now)
        opened = self.actions.open_trade(
            state,
            now,
            symbol=self._rng.choice(symbols),
            direction=self._rng.choice(("up", "down")),
            stake=self._rng.uniform(*_STAKE[state.account.profile]),
            duration_s=self._rng.uniform(*self.config.trade_duration_s),
        )
        if opened is None:
            return None
        event, trade = opened
        due = now + timedelta(seconds=trade.duration_s)
        self._schedule(due, "settle", (state.account.account_id, event.event_id, trade))
        return event

    def _settle(self, now: datetime, account_id: str, opened_id: str, trade: TradeOpened) -> Event:
        return self.actions.settle(self.world.states[account_id], now, opened_id, trade)

    def _deposit(self, state: AccountState, now: datetime) -> Event:
        instrument = self._rng.choice(state.account.instruments)
        failed = self._rng.random() < self.config.deposit_failure_rate
        return self.actions.deposit(
            state,
            now,
            instrument=instrument,
            amount=float(self._rng.randint(*_DEPOSIT[state.account.profile])),
            failure_reason=self._rng.choice(_FAILURE_REASONS) if failed else None,
        )

    def _withdrawal(self, state: AccountState, now: datetime) -> Event | None:
        if state.balance < _MIN_WITHDRAWAL:
            return self._deposit(state, now)
        config = self.config
        if (
            state.last_deposit_at is not None
            and (now - state.last_deposit_at).total_seconds() < config.withdrawal_cooldown_s
            and self._rng.random() >= config.impulsive_withdrawal_chance
        ):
            return self._trade(state, now)
        instruments = {i.fingerprint: i for i in state.account.instruments}
        # Back to the instrument the money last came from, or the main one on file.
        fallback = state.account.instruments[0]
        destination = instruments.get(state.last_deposit_fp or "", fallback)
        return self.actions.withdraw(
            state, now, destination=destination, amount=state.balance * self._rng.uniform(0.2, 0.8)
        )

    def _credentials(self, state: AccountState, now: datetime) -> Event:
        return self.actions.change_credentials(state, now, self._rng.choice(_CREDENTIALS))

    def _signup(self, now: datetime) -> Event:
        state = self.world.open_account(now)
        account = state.account
        event = self.actions.signup(
            state,
            now,
            device_fp=self._rng.choice(account.devices),
            ip=account.home_ip,
            length_s=self._rng.uniform(*self.config.session_length_s),
        )
        if self._rng.random() < self.config.bonus_chance:
            delay = self._rng.uniform(*self.config.bonus_delay_s)
            self._schedule(now + timedelta(seconds=delay), "bonus", account.account_id)
        return event

    def _bonus(self, now: datetime, account_id: str) -> Event:
        return self.actions.bonus(self.world.states[account_id], now, self.config.signup_bonus)
