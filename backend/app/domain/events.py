"""The event envelope and one payload model per event type.

Every event the platform sees has the same envelope. The payload is stored as plain JSON but is
checked against the model for its type whenever an Event is built, so a malformed event cannot
enter the pipeline.
"""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, ClassVar, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
)

from app.domain.ids import IdGenerator


class EventType(StrEnum):
    ACCOUNT_OPENED = "account_opened"
    LOGIN = "login"
    CREDENTIALS_CHANGED = "credentials_changed"
    DEPOSIT_ATTEMPT = "deposit_attempt"
    BONUS_CREDITED = "bonus_credited"
    TRADE_OPENED = "trade_opened"
    TRADE_SETTLED = "trade_settled"
    WITHDRAWAL_REQUESTED = "withdrawal_requested"


def _to_cents(value: float) -> float:
    return round(value, 2)


# One currency (USD) across the demo. Floats rounded to cents: simple, and good enough for
# synthetic money. A real ledger would use integer minor units or decimals.
Money = Annotated[float, Field(gt=0), AfterValidator(_to_cents)]
MoneyOrZero = Annotated[float, Field(ge=0), AfterValidator(_to_cents)]

PaymentMethod = Literal["card", "ewallet", "bank_transfer", "crypto"]
Direction = Literal["up", "down"]
CredentialsChange = Literal["password", "email", "phone", "two_factor"]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event_type: ClassVar[EventType]


class AccountOpened(Payload):
    event_type = EventType.ACCOUNT_OPENED

    display_name: str
    country: str
    device_fp: str
    ip: str


class Login(Payload):
    event_type = EventType.LOGIN

    device_fp: str
    ip: str
    country: str


class CredentialsChanged(Payload):
    event_type = EventType.CREDENTIALS_CHANGED

    changed: CredentialsChange
    device_fp: str
    ip: str


class DepositAttempt(Payload):
    event_type = EventType.DEPOSIT_ATTEMPT

    amount: Money
    currency: str = "USD"
    method: PaymentMethod
    # Opaque fingerprint such as card_fp_8f2a11. Never a card or account number.
    instrument_fp: str
    status: Literal["succeeded", "failed"]
    failure_reason: str | None = None


class BonusCredited(Payload):
    event_type = EventType.BONUS_CREDITED

    amount: Money
    currency: str = "USD"
    bonus_type: Literal["signup"] = "signup"


class TradeOpened(Payload):
    event_type = EventType.TRADE_OPENED

    trade_id: str
    symbol: str
    direction: Direction
    stake: Money
    entry_quote: float
    duration_s: float = Field(gt=0)


class TradeSettled(Payload):
    event_type = EventType.TRADE_SETTLED

    trade_id: str
    opened_event_id: str
    symbol: str
    exit_quote: float
    payout: MoneyOrZero


class WithdrawalRequested(Payload):
    event_type = EventType.WITHDRAWAL_REQUESTED

    amount: Money
    currency: str = "USD"
    method: PaymentMethod
    destination_fp: str
    # Status at the moment of the request. Later changes (a reviewer's hold) are tracked
    # separately; events are never edited.
    status: Literal["pending", "completed", "held", "rejected"] = "pending"


PAYLOAD_MODELS: dict[EventType, type[Payload]] = {
    model.event_type: model for model in Payload.__subclasses__()
}


class Event(BaseModel):
    model_config = ConfigDict(frozen=True)

    event_id: str
    type: EventType
    account_id: str
    occurred_at: AwareDatetime
    payload: dict[str, Any]

    @field_validator("payload")
    @classmethod
    def _payload_matches_type(cls, payload: dict[str, Any], info: ValidationInfo) -> dict[str, Any]:
        event_type = info.data.get("type")
        if event_type is None:  # the type itself was invalid; that error is reported already
            return payload
        return PAYLOAD_MODELS[event_type].model_validate(payload).model_dump(mode="json")

    @property
    def data(self) -> Payload:
        """The payload as its typed model."""
        return PAYLOAD_MODELS[self.type].model_validate(self.payload)


def new_event(ids: IdGenerator, account_id: str, occurred_at: datetime, payload: Payload) -> Event:
    return Event(
        event_id=ids.new("evt"),
        type=payload.event_type,
        account_id=account_id,
        occurred_at=occurred_at,
        payload=payload.model_dump(mode="json"),
    )
