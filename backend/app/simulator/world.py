"""The simulator's private picture of the world: who exists, what they hold, who is logged in."""

import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from app.domain.accounts import Account, BehaviourProfile
from app.simulator.population import AccountFactory

_STARTING_BALANCE = {
    BehaviourProfile.DORMANT: (0, 30),
    BehaviourProfile.CASUAL: (20, 300),
    BehaviourProfile.ACTIVE: (100, 2_000),
    BehaviourProfile.HIGH_ROLLER: (2_000, 20_000),
}


@dataclass
class Session:
    device_fp: str
    ip: str
    country: str
    expires_at: datetime


@dataclass
class AccountState:
    account: Account
    balance: float = 0.0
    session: Session | None = None
    # The instrument of the last successful deposit: ordinary withdrawals go back to it.
    last_deposit_fp: str | None = None
    last_deposit_at: datetime | None = None


class World:
    def __init__(
        self, accounts: Sequence[Account], factory: AccountFactory, rng: random.Random
    ) -> None:
        self.states: dict[str, AccountState] = {
            account.account_id: AccountState(
                account, round(rng.uniform(*_STARTING_BALANCE[account.profile]), 2)
            )
            for account in accounts
        }
        self.factory = factory
        # Accounts a scenario is driving. Background traffic leaves them alone meanwhile.
        self.reserved: set[str] = set()
        # Accounts of replayed recordings: reserved for good, so their history stays exactly
        # what was recorded.
        self.private: set[str] = set()
        self._new_accounts: list[Account] = []

    def open_account(self, now: datetime) -> AccountState:
        return self.add(self.factory.make(signed_up_at=now))

    def add(self, account: Account, *, private: bool = False) -> AccountState:
        """A new account, with nothing in it yet. It is announced by `drain_new_accounts`.
        A private account is never used by background traffic or another scenario."""
        state = AccountState(account)
        self.states[account.account_id] = state
        self._new_accounts.append(account)
        if private:
            self.private.add(account.account_id)
            self.reserved.add(account.account_id)
        return state

    def reserve(self, account_ids: Iterable[str]) -> None:
        self.reserved.update(account_ids)

    def release(self, account_ids: Iterable[str]) -> None:
        """Hand accounts back to background traffic, logged out."""
        for account_id in account_ids:
            if account_id in self.private:
                continue
            self.reserved.discard(account_id)
            self.states[account_id].session = None

    def drain_new_accounts(self) -> list[Account]:
        """Accounts opened since the last call, so they can be announced to the rest of the app."""
        drained, self._new_accounts = self._new_accounts, []
        return drained
