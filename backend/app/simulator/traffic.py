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
from app.domain.events import (
    AccountOpened,
    BonusCredited,
    CredentialsChanged,
    DepositAttempt,
    Event,
    Login,
    TradeOpened,
    TradeSettled,
    WithdrawalRequested,
    new_event,
)
from app.domain.ids import IdGenerator
from app.market.prices import PriceBook
from app.simulator.world import AccountState, Session, World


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
_CREDENTIALS = ("password", "email", "phone", "two_factor")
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
        self.prices = prices
        self.config = config or TrafficConfig()
        self._bus = bus
        self._ids = ids
        self._clock = clock
        self._rng = rng or random.Random()
        # Things that must happen later: (due time, tie-breaker, kind, details).
        self._scheduled: list[tuple[datetime, int, str, Any]] = []
        self._sequence = 0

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
        for state in self.world.states.values():
            logged_in = state.session is not None and state.session.expires_at > now
            (online if logged_in else offline).append(state)
        return online, offline

    def _schedule(self, due: datetime, kind: str, details: Any) -> None:
        self._sequence += 1
        heapq.heappush(self._scheduled, (due, self._sequence, kind, details))

    def _session(self, state: AccountState, now: datetime) -> Session:
        account = state.account
        length = self._rng.uniform(*self.config.session_length_s)
        return Session(
            device_fp=self._rng.choice(account.devices),
            ip=account.home_ip,
            country=account.country,
            expires_at=now + timedelta(seconds=length),
        )

    def _login(self, state: AccountState, now: datetime) -> Event:
        session = state.session = self._session(state, now)
        payload = Login(device_fp=session.device_fp, ip=session.ip, country=session.country)
        return new_event(self._ids, state.account.account_id, now, payload)

    def _trade(self, state: AccountState, now: datetime) -> Event | None:
        symbols = self.prices.symbols()
        if not symbols:
            return None
        if state.balance < _MIN_STAKE:
            return self._deposit(state, now)
        tick = self.prices.latest(self._rng.choice(symbols))
        assert tick is not None
        wanted = self._rng.uniform(*_STAKE[state.account.profile])
        payload = TradeOpened(
            trade_id=self._ids.new("trd"),
            symbol=tick.symbol,
            direction=self._rng.choice(("up", "down")),
            stake=min(wanted, state.balance),
            entry_quote=tick.quote,
            duration_s=round(self._rng.uniform(*self.config.trade_duration_s), 1),
        )
        event = new_event(self._ids, state.account.account_id, now, payload)
        state.balance = round(max(state.balance - payload.stake, 0.0), 2)
        due = now + timedelta(seconds=payload.duration_s)
        self._schedule(due, "settle", (state.account.account_id, event.event_id, payload))
        return event

    def _settle(self, now: datetime, account_id: str, opened_id: str, trade: TradeOpened) -> Event:
        tick = self.prices.latest(trade.symbol)
        exit_quote = tick.quote if tick is not None else trade.entry_quote
        if trade.direction == "up":
            won = exit_quote > trade.entry_quote
        else:
            won = exit_quote < trade.entry_quote
        payload = TradeSettled(
            trade_id=trade.trade_id,
            opened_event_id=opened_id,
            symbol=trade.symbol,
            exit_quote=exit_quote,
            payout=trade.stake * self.config.payout_multiplier if won else 0.0,
        )
        state = self.world.states[account_id]
        state.balance = round(state.balance + payload.payout, 2)
        return new_event(self._ids, account_id, now, payload)

    def _deposit(self, state: AccountState, now: datetime) -> Event:
        instrument = self._rng.choice(state.account.instruments)
        failed = self._rng.random() < self.config.deposit_failure_rate
        payload = DepositAttempt(
            amount=float(self._rng.randint(*_DEPOSIT[state.account.profile])),
            method=instrument.method,
            instrument_fp=instrument.fingerprint,
            status="failed" if failed else "succeeded",
            failure_reason=self._rng.choice(_FAILURE_REASONS) if failed else None,
        )
        if not failed:
            state.balance = round(state.balance + payload.amount, 2)
            state.last_deposit_fp = instrument.fingerprint
        return new_event(self._ids, state.account.account_id, now, payload)

    def _withdrawal(self, state: AccountState, now: datetime) -> Event:
        if state.balance < _MIN_WITHDRAWAL:
            return self._deposit(state, now)
        instruments = {i.fingerprint: i for i in state.account.instruments}
        # Back to the instrument the money last came from, or the main one on file.
        fallback = state.account.instruments[0]
        destination = instruments.get(state.last_deposit_fp or "", fallback)
        payload = WithdrawalRequested(
            amount=state.balance * self._rng.uniform(0.2, 0.8),
            method=destination.method,
            destination_fp=destination.fingerprint,
        )
        state.balance = round(max(state.balance - payload.amount, 0.0), 2)
        return new_event(self._ids, state.account.account_id, now, payload)

    def _credentials(self, state: AccountState, now: datetime) -> Event:
        assert state.session is not None
        payload = CredentialsChanged(
            changed=self._rng.choice(_CREDENTIALS),
            device_fp=state.session.device_fp,
            ip=state.session.ip,
        )
        return new_event(self._ids, state.account.account_id, now, payload)

    def _signup(self, now: datetime) -> Event:
        state = self.world.open_account(now)
        session = state.session = self._session(state, now)
        account = state.account
        if self._rng.random() < self.config.bonus_chance:
            delay = self._rng.uniform(*self.config.bonus_delay_s)
            self._schedule(now + timedelta(seconds=delay), "bonus", account.account_id)
        payload = AccountOpened(
            display_name=account.display_name,
            country=account.country,
            device_fp=session.device_fp,
            ip=session.ip,
        )
        return new_event(self._ids, account.account_id, now, payload)

    def _bonus(self, now: datetime, account_id: str) -> Event:
        payload = BonusCredited(amount=self.config.signup_bonus)
        state = self.world.states[account_id]
        state.balance = round(state.balance + payload.amount, 2)
        return new_event(self._ids, account_id, now, payload)
