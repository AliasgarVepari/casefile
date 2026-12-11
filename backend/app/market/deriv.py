"""Live prices from Deriv's public market data WebSocket.

Read-only: the only calls made are `active_symbols`, `ticks` and `forget`. No authentication,
no trading, no account calls. One connection serves the whole app, however many browsers are
watching.

Written against https://developers.deriv.com/llms/ticks.md and its sibling pages as read on
11 Dec 2026, and checked against the live API the same day. Two things worth knowing:

- `pip_size` on a tick is a number of decimal places; on `active_symbols` it is a price
  increment. Only the tick's is used here.
- Subscribing to several symbols in one call gives one subscription id for all of them.
"""

import asyncio
import contextlib
import json
import logging
import random
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import websockets

from app.bus.base import EventBus
from app.bus.topics import TICKS
from app.domain.market import Tick
from app.market.prices import PriceBook

logger = logging.getLogger(__name__)

PUBLIC_WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"

# Synthetic indices trade around the clock, so they are the first choice of substitute.
_ALWAYS_OPEN_MARKET = "synthetic_index"


class FeedError(Exception):
    """The live feed cannot be used right now. The client reconnects after one of these."""


class Transport(Protocol):
    """The part of a WebSocket connection the client uses."""

    async def send(self, message: str) -> None: ...
    async def recv(self) -> str | bytes: ...
    async def close(self) -> None: ...


Connect = Callable[[str], Awaitable[Transport]]
Sleep = Callable[[float], Awaitable[None]]


async def open_websocket(url: str) -> Transport:
    return await websockets.connect(url, open_timeout=10, max_size=1_000_000)


@dataclass(frozen=True)
class DerivConfig:
    url: str = PUBLIC_WS_URL
    # Subscribed to if open; otherwise replaced. Its length is how many symbols are followed.
    preferred_symbols: tuple[str, ...] = ("R_50", "R_75", "R_100")
    # No message for this long means the connection is dead, whatever the socket says.
    stale_after_s: float = 10.0
    request_timeout_s: float = 10.0
    backoff_base_s: float = 1.0
    backoff_cap_s: float = 30.0


def choose_symbols(active: Sequence[Mapping[str, Any]], preferred: Sequence[str]) -> list[str]:
    """Pick symbols to follow from an `active_symbols` reply.

    Preferred symbols that are open come first, in the order given. Any that are closed or
    suspended are replaced by the most traded open symbols, synthetic indices before others.
    """
    tradable = {
        str(entry["underlying_symbol"]): entry
        for entry in active
        if entry.get("exchange_is_open") == 1 and entry.get("is_trading_suspended") == 0
    }
    chosen = [symbol for symbol in preferred if symbol in tradable]
    substitutes = sorted(
        (symbol for symbol in tradable if symbol not in chosen),
        key=lambda symbol: (
            tradable[symbol].get("market") != _ALWAYS_OPEN_MARKET,
            -int(tradable[symbol].get("trade_count", 0)),
            symbol,
        ),
    )
    chosen += substitutes[: max(len(preferred) - len(chosen), 0)]
    if not chosen:
        raise FeedError("no symbol is open for trading")
    return chosen


def parse_tick(message: Mapping[str, Any]) -> Tick | None:
    """The tick in a `tick` message, or None if the message is anything else."""
    body = message.get("tick")
    if message.get("msg_type") != "tick" or not isinstance(body, Mapping):
        return None
    try:
        quote = float(body["quote"])
        return Tick(
            symbol=str(body["symbol"]),
            quote=quote,
            bid=float(body.get("bid", quote)),
            ask=float(body.get("ask", quote)),
            epoch=int(body["epoch"]),
            pip_size=int(body["pip_size"]),
            source="live",
        )
    except (KeyError, TypeError, ValueError):
        return None


def backoff_delay(attempt: int, *, base_s: float, cap_s: float, rng: random.Random) -> float:
    """Seconds to wait before reconnect number `attempt` (counted from 0).

    The ceiling doubles each time up to the cap. The wait is a random point in its upper half,
    so a reconnecting client never hammers the server in step with others.
    """
    ceiling = min(cap_s, base_s * 2 ** min(attempt, 30))
    return ceiling * rng.uniform(0.5, 1.0)


class DerivTickClient:
    def __init__(
        self,
        prices: PriceBook,
        bus: EventBus,
        *,
        config: DerivConfig | None = None,
        connect: Connect = open_websocket,
        rng: random.Random | None = None,
        sleep: Sleep = asyncio.sleep,
        on_status: Callable[[bool], None] | None = None,
    ) -> None:
        self.prices = prices
        self.config = config or DerivConfig()
        # The symbols of the current (or most recent) subscription.
        self.symbols: tuple[str, ...] = ()
        self._bus = bus
        self._connect = connect
        self._rng = rng or random.Random()
        self._sleep = sleep
        self._on_status = on_status
        self._delivering = False

    async def run(self) -> None:
        """Keep one connection alive until cancelled, reconnecting with backoff."""
        attempt = 0
        while True:
            failure = "connection ended"
            try:
                await self._session()
            except Exception as error:
                failure = f"{type(error).__name__}: {error}"
            if self._delivering:
                attempt = 0  # the feed was working, so start again with short waits
                self._report(False)
            delay = backoff_delay(
                attempt,
                base_s=self.config.backoff_base_s,
                cap_s=self.config.backoff_cap_s,
                rng=self._rng,
            )
            attempt += 1
            logger.warning("live price feed lost (%s); retrying in %.1fs", failure, delay)
            await self._sleep(delay)

    async def _session(self) -> None:
        """One connection, from opening it to losing it."""
        config = self.config
        connection = await asyncio.wait_for(self._connect(config.url), config.request_timeout_s)
        subscriptions: set[str] = set()
        try:
            await self._send(connection, {"active_symbols": "brief", "req_id": 1})
            reply = await self._receive(connection, config.request_timeout_s)
            symbols = choose_symbols(reply.get("active_symbols") or [], config.preferred_symbols)
            self.symbols = tuple(symbols)
            await self._send(connection, {"ticks": symbols, "subscribe": 1, "req_id": 2})
            while True:
                message = await self._receive(connection, config.stale_after_s)
                subscription = message.get("subscription")
                if isinstance(subscription, Mapping) and "id" in subscription:
                    subscriptions.add(str(subscription["id"]))
                tick = parse_tick(message)
                if tick is None or tick.symbol not in symbols:
                    continue
                self.prices.update(tick)
                await self._bus.publish(TICKS, tick)
                self._report(True)
        finally:
            await self._hang_up(connection, subscriptions)

    async def _send(self, connection: Transport, request: dict[str, Any]) -> None:
        await connection.send(json.dumps(request))

    async def _receive(self, connection: Transport, timeout_s: float) -> dict[str, Any]:
        try:
            raw = await asyncio.wait_for(connection.recv(), timeout_s)
        except TimeoutError:
            raise FeedError(f"nothing received for {timeout_s:g}s") from None
        message = json.loads(raw)
        if not isinstance(message, dict):
            raise FeedError("unexpected message from the feed")
        error = message.get("error")
        if error:
            code = error.get("code", "Error") if isinstance(error, Mapping) else "Error"
            text = error.get("message", "") if isinstance(error, Mapping) else str(error)
            raise FeedError(f"{code}: {text}")
        return message

    async def _hang_up(self, connection: Transport, subscriptions: set[str]) -> None:
        """Unsubscribe and close. Best effort: the connection may already be gone."""
        with contextlib.suppress(Exception):
            async with asyncio.timeout(2):
                for subscription in sorted(subscriptions):
                    await self._send(connection, {"forget": subscription, "req_id": 3})
                await connection.close()

    def _report(self, delivering: bool) -> None:
        if delivering == self._delivering:
            return
        self._delivering = delivering
        if self._on_status is not None:
            self._on_status(delivering)
