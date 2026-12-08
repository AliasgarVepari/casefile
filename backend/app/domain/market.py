from typing import Literal

from pydantic import BaseModel, ConfigDict

PriceSource = Literal["live", "simulated"]


class Tick(BaseModel):
    """One price update. Same fields whether it came from the live feed or the fallback."""

    model_config = ConfigDict(frozen=True)

    symbol: str
    quote: float
    bid: float
    ask: float
    epoch: int
    pip_size: int  # number of decimal places in the quote
    source: PriceSource
