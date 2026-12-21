"""One scenario run: the accounts it drives and its steps, each due a set time after it starts.

A scenario's builder decides everything that can be decided up front (who, how much, when)
and registers steps. Steps that depend on the moment, such as a trade's price, are worked out
when they run. Everything random comes from the director's generator, so a seed replays a
scenario exactly.
"""

import heapq
import random
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from app.domain.accounts import Account, BehaviourProfile, PaymentInstrument
from app.domain.cases import Typology
from app.domain.events import CredentialsChange, Direction, Event
from app.simulator.actions import Actions
from app.simulator.ground_truth import Origin, ScenarioCode, ScenarioRecord
from app.simulator.population import AccountFactory
from app.simulator.world import AccountState, World

if TYPE_CHECKING:
    from app.simulator.scenarios.levels import LevelSpec
    from app.simulator.scenarios.recorded import RecordedScenario

Step = Callable[[datetime], Event | None]
# Worked out when the step runs, from the account as it is then.
Amount = float | Callable[[AccountState], float]
SymbolChoice = str | Callable[[], str | None] | None

# Long enough for any scenario: its accounts must not be logged out halfway through.
SESSION_S = 180.0
# "Existing" accounts signed up at least this long before the scenario.
ESTABLISHED = timedelta(days=1)


class UnknownScenario(KeyError):
    pass


class ScenarioUnavailable(Exception):
    """The scenario cannot start right now (no prices yet, too many running, no one to use)."""


@dataclass(frozen=True)
class ScenarioSpec:
    code: ScenarioCode
    name: str
    description: str
    fraud: bool
    typology: Typology
    # Scenarios built around trading cannot start before there is a price.
    needs_prices: bool
    build: Callable[["Script"], None]
    # Level 1: one rule flags it, graded as the truth would have it (docs/design.md, section 5).
    level: int = 1


class Script:
    def __init__(
        self,
        spec: "ScenarioSpec | LevelSpec",
        run_id: str,
        start: datetime,
        *,
        world: World,
        actions: Actions,
        rng: random.Random,
        origin: Origin,
    ) -> None:
        self.spec = spec
        self.run_id = run_id
        self.start = start
        self.origin = origin
        self.world = world
        self.actions = actions
        self.rng = rng
        self.account_ids: list[str] = []
        self.events: list[Event] = []
        self._steps: list[tuple[datetime, int, Step]] = []
        self._sequence = 0
        # Set when this run plays back a recording instead of a generated scenario.
        self.recording: RecordedScenario | None = None

    @property
    def factory(self) -> AccountFactory:
        return self.world.factory

    @property
    def finished(self) -> bool:
        return not self._steps

    def record(self, finished_at: datetime | None = None) -> ScenarioRecord:
        return ScenarioRecord(
            run_id=self.run_id,
            scenario=self.spec.code,
            level=self.spec.level,
            fraud=self.spec.fraud,
            typology=self.spec.typology,
            origin=self.origin,
            account_ids=list(self.account_ids),
            event_ids=[event.event_id for event in self.events],
            started_at=self.start,
            finished_at=finished_at,
        )

    # --- running ---

    def run_due(self, now: datetime) -> list[Event]:
        """Run every step that is due, in order. A step may add later steps."""
        produced: list[Event] = []
        while self._steps and self._steps[0][0] <= now:
            _, _, step = heapq.heappop(self._steps)
            event = step(now)
            if event is not None:
                produced.append(event)
        self.events += produced
        return produced

    def at(self, offset_s: float, step: Step) -> None:
        self._at(self.start + timedelta(seconds=offset_s), step)

    def _at(self, due: datetime, step: Step) -> None:
        self._sequence += 1
        heapq.heappush(self._steps, (due, self._sequence, step))

    # --- choosing accounts ---

    def existing(
        self,
        *,
        profiles: Iterable[BehaviourProfile] = (),
        min_balance: float = 0.0,
        needs: Callable[[Account], bool] = lambda _: True,
    ) -> str:
        """Reserve an established account nobody else is using, preferably one that is offline
        and fits the description. Requirements are relaxed one by one rather than give up."""
        wanted = set(profiles)
        free = [
            state
            for account_id, state in self.world.states.items()
            if account_id not in self.world.reserved
            and account_id not in self.account_ids
            and state.account.signed_up_at <= self.start - ESTABLISHED
            and needs(state.account)
        ]
        offline = [s for s in free if s.session is None or s.session.expires_at <= self.start]
        for pool, check_profile, check_balance in (
            (offline, True, True),
            (offline, False, True),
            (offline, False, False),
            (free, False, False),
        ):
            candidates = [
                s
                for s in pool
                if (not check_profile or not wanted or s.account.profile in wanted)
                and (not check_balance or s.balance >= min_balance)
            ]
            if candidates:
                chosen = self.rng.choice(candidates).account.account_id
                self.account_ids.append(chosen)
                return chosen
        raise ScenarioUnavailable("no account is free to take part")

    def new_account(self, offset_s: float, **changes: object) -> Account:
        """An account that will sign up `offset_s` into the scenario. `changes` override what
        the factory would give it, such as a device shared with others."""
        account = self.factory.make(signed_up_at=self.start + timedelta(seconds=offset_s))
        if changes:
            account = account.model_copy(update=changes)
        self.account_ids.append(account.account_id)
        return account

    def state(self, account_id: str) -> AccountState:
        return self.world.states[account_id]

    # --- what the accounts do ---

    def signup(
        self,
        offset_s: float,
        account: Account,
        *,
        device_fp: str | None = None,
        ip: str | None = None,
    ) -> None:
        def step(now: datetime) -> Event:
            state = self.world.add(account)
            return self.actions.signup(
                state,
                now,
                device_fp=device_fp or account.devices[0],
                ip=ip or account.home_ip,
                length_s=SESSION_S,
            )

        self.at(offset_s, step)

    def login(
        self,
        offset_s: float,
        account_id: str,
        *,
        device_fp: str | None = None,
        ip: str | None = None,
        country: str | None = None,
    ) -> None:
        def step(now: datetime) -> Event:
            account = self.state(account_id).account
            return self.actions.login(
                self.state(account_id),
                now,
                device_fp=device_fp or account.devices[0],
                ip=ip or account.home_ip,
                country=country or account.country,
                length_s=SESSION_S,
            )

        self.at(offset_s, step)

    def bonus(self, offset_s: float, account_id: str, amount: float) -> None:
        self.at(offset_s, lambda now: self.actions.bonus(self.state(account_id), now, amount))

    def deposit(
        self,
        offset_s: float,
        account_id: str,
        instrument: PaymentInstrument,
        amount: float,
        *,
        failure_reason: str | None = None,
    ) -> None:
        self.at(
            offset_s,
            lambda now: self.actions.deposit(
                self.state(account_id),
                now,
                instrument=instrument,
                amount=amount,
                failure_reason=failure_reason,
            ),
        )

    def trade(
        self,
        offset_s: float,
        account_id: str,
        *,
        stake: Amount,
        duration_s: float,
        direction: Direction | Callable[[], Direction | None] | None = None,
        symbol: SymbolChoice = None,
    ) -> None:
        """Open a trade and settle it when it expires. With no symbol, any symbol priced at
        that moment; with no direction, a coin toss."""

        def step(now: datetime) -> Event | None:
            state = self.state(account_id)
            chosen = symbol() if callable(symbol) else symbol or self.any_symbol()
            side = direction() if callable(direction) else direction
            if chosen is None:
                return None
            opened = self.actions.open_trade(
                state,
                now,
                symbol=chosen,
                direction=side or self.rng.choice(("up", "down")),
                stake=stake(state) if callable(stake) else stake,
                duration_s=duration_s,
            )
            if opened is None:
                return None
            event, trade = opened
            self._at(
                now + timedelta(seconds=trade.duration_s),
                lambda later: self.actions.settle(state, later, event.event_id, trade),
            )
            return event

        self.at(offset_s, step)

    def withdraw(
        self, offset_s: float, account_id: str, destination: PaymentInstrument, amount: Amount
    ) -> None:
        def step(now: datetime) -> Event | None:
            state = self.state(account_id)
            value = amount(state) if callable(amount) else amount
            if value < 0.01:
                return None
            return self.actions.withdraw(state, now, destination=destination, amount=value)

        self.at(offset_s, step)

    def change_credentials(
        self, offset_s: float, account_id: str, changed: CredentialsChange
    ) -> None:
        self.at(
            offset_s,
            lambda now: self.actions.change_credentials(self.state(account_id), now, changed),
        )

    def any_symbol(self) -> str | None:
        symbols = self.actions.prices.symbols()
        return self.rng.choice(sorted(symbols)) if symbols else None
