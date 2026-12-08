from app.domain.market import Tick


class PriceBook:
    """The latest tick for each symbol. Whoever is feeding prices keeps it current."""

    def __init__(self) -> None:
        self._latest: dict[str, Tick] = {}

    def update(self, tick: Tick) -> None:
        self._latest[tick.symbol] = tick

    def latest(self, symbol: str) -> Tick | None:
        return self._latest.get(symbol)

    def symbols(self) -> list[str]:
        return list(self._latest)
