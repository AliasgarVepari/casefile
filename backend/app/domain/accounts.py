from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict

from app.domain.events import PaymentMethod


class BehaviourProfile(StrEnum):
    DORMANT = "dormant"
    CASUAL = "casual"
    ACTIVE = "active"
    HIGH_ROLLER = "high_roller"


class PaymentInstrument(BaseModel):
    model_config = ConfigDict(frozen=True)

    # Opaque fingerprint such as card_fp_8f2a11. Never a card or account number.
    fingerprint: str
    method: PaymentMethod


class Account(BaseModel):
    """What the platform knows about a customer. Entirely synthetic."""

    model_config = ConfigDict(frozen=True)

    account_id: str
    display_name: str
    country: str
    signed_up_at: AwareDatetime
    home_ip: str
    devices: tuple[str, ...]
    instruments: tuple[PaymentInstrument, ...]
    profile: BehaviourProfile
