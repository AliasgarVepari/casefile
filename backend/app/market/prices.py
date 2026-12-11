from app.domain.market import PriceSource, Tick


class PriceBook:
    """The latest tick for each symbol. Whoever is feeding prices keeps it current."""

    def __init__(self) -> None:
        self._latest: dict[str, Tick] = {}
        # Where the most recent tick came from. None until the first one arrives.
        self.source: PriceSource | None = None

    def update(self, tick: Tick) -> None:
        self._latest[tick.symbol] = tick
        self.source = tick.source

    def latest(self, symbol: str) -> Tick | None:
        """The last known price, however old. Open trades are settled against this."""
        return self._latest.get(symbol)

    def symbols(self) -> list[str]:
        """Symbols that can be traded now: those priced by the feed currently in charge.

        After a switch between live and simulated prices, a symbol the new feed has not priced
        yet still holds a price from the old one. It is left out until the new feed reaches it.
        """
        return [symbol for symbol, tick in self._latest.items() if tick.source == self.source]
