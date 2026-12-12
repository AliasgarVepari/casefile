"""What a customer can do, as events. Shared by background traffic and the scenarios.

Each method makes the event and keeps the world in step (balances, sessions). None of them
decides anything or draws a random number: the caller chooses, so a scenario can choose
differently from ordinary traffic and still produce events of exactly the same shape.
"""

from datetime import datetime, timedelta

from app.domain.accounts import PaymentInstrument
from app.domain.events import (
    AccountOpened,
    BonusCredited,
    CredentialsChange,
    CredentialsChanged,
    DepositAttempt,
    Direction,
    Event,
    Login,
    Payload,
    TradeOpened,
    TradeSettled,
    WithdrawalRequested,
    new_event,
)
from app.domain.ids import IdGenerator
from app.market.prices import PriceBook
from app.simulator.world import AccountState, Session


class Actions:
    def __init__(
        self, prices: PriceBook, ids: IdGenerator, *, payout_multiplier: float = 1.95
    ) -> None:
        self.prices = prices
        self.payout_multiplier = payout_multiplier
        self._ids = ids

    def _event(self, state: AccountState, now: datetime, payload: Payload) -> Event:
        return new_event(self._ids, state.account.account_id, now, payload)

    def login(
        self,
        state: AccountState,
        now: datetime,
        *,
        device_fp: str,
        ip: str,
        country: str,
        length_s: float,
    ) -> Event:
        state.session = Session(device_fp, ip, country, now + timedelta(seconds=length_s))
        return self._event(state, now, Login(device_fp=device_fp, ip=ip, country=country))

    def signup(
        self, state: AccountState, now: datetime, *, device_fp: str, ip: str, length_s: float
    ) -> Event:
        account = state.account
        state.session = Session(device_fp, ip, account.country, now + timedelta(seconds=length_s))
        payload = AccountOpened(
            display_name=account.display_name, country=account.country, device_fp=device_fp, ip=ip
        )
        return self._event(state, now, payload)

    def bonus(self, state: AccountState, now: datetime, amount: float) -> Event:
        payload = BonusCredited(amount=amount)
        state.balance = round(state.balance + payload.amount, 2)
        return self._event(state, now, payload)

    def deposit(
        self,
        state: AccountState,
        now: datetime,
        *,
        instrument: PaymentInstrument,
        amount: float,
        failure_reason: str | None = None,
    ) -> Event:
        payload = DepositAttempt(
            amount=amount,
            method=instrument.method,
            instrument_fp=instrument.fingerprint,
            status="failed" if failure_reason else "succeeded",
            failure_reason=failure_reason,
        )
        if failure_reason is None:
            state.balance = round(state.balance + payload.amount, 2)
            state.last_deposit_fp = instrument.fingerprint
            state.last_deposit_at = now
        return self._event(state, now, payload)

    def open_trade(
        self,
        state: AccountState,
        now: datetime,
        *,
        symbol: str,
        direction: Direction,
        stake: float,
        duration_s: float,
    ) -> tuple[Event, TradeOpened] | None:
        """Open a trade at the latest price. None if the symbol has no price or the balance
        cannot cover any stake."""
        tick = self.prices.latest(symbol)
        stake = min(stake, state.balance)
        if tick is None or stake < 0.01:
            return None
        payload = TradeOpened(
            trade_id=self._ids.new("trd"),
            symbol=symbol,
            direction=direction,
            stake=stake,
            entry_quote=tick.quote,
            duration_s=round(duration_s, 1),
        )
        state.balance = round(max(state.balance - payload.stake, 0.0), 2)
        return self._event(state, now, payload), payload

    def settle(
        self, state: AccountState, now: datetime, opened_event_id: str, trade: TradeOpened
    ) -> Event:
        """Settle against the latest price. A flat price is a loss."""
        tick = self.prices.latest(trade.symbol)
        exit_quote = tick.quote if tick is not None else trade.entry_quote
        if trade.direction == "up":
            won = exit_quote > trade.entry_quote
        else:
            won = exit_quote < trade.entry_quote
        payload = TradeSettled(
            trade_id=trade.trade_id,
            opened_event_id=opened_event_id,
            symbol=trade.symbol,
            exit_quote=exit_quote,
            payout=trade.stake * self.payout_multiplier if won else 0.0,
        )
        state.balance = round(state.balance + payload.payout, 2)
        return self._event(state, now, payload)

    def withdraw(
        self, state: AccountState, now: datetime, *, destination: PaymentInstrument, amount: float
    ) -> Event:
        payload = WithdrawalRequested(
            amount=min(amount, state.balance),
            method=destination.method,
            destination_fp=destination.fingerprint,
        )
        state.balance = round(max(state.balance - payload.amount, 0.0), 2)
        return self._event(state, now, payload)

    def change_credentials(
        self, state: AccountState, now: datetime, changed: CredentialsChange
    ) -> Event:
        """Made from the current session's device and address."""
        assert state.session is not None, "credentials are changed while logged in"
        payload = CredentialsChanged(
            changed=changed, device_fp=state.session.device_fp, ip=state.session.ip
        )
        return self._event(state, now, payload)
