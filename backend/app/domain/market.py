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


class MarketWindow(BaseModel):
    """What one symbol's price did over a time window, from the stored ticks."""

    model_config = ConfigDict(frozen=True)

    symbol: str
    first_epoch: int
    last_epoch: int
    tick_count: int
    open: float
    close: float
    high: float
    low: float
    change: float  # close minus open
    change_pct: float
    # "simulated" appears here whenever any tick in the window came from the fallback feed.
    sources: list[PriceSource]
