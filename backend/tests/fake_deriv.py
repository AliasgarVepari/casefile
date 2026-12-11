"""A stand-in for the public market data WebSocket, so no test touches the network.

It answers the three calls the client is allowed to make (`active_symbols`, `ticks`, `forget`)
with messages shaped like the real ones, captured from the live API on 11 Dec 2026.
"""

import asyncio
import json
from typing import Any

SUBSCRIPTION_ID = "6b7b5809-bdaa-49b2-bcd5-f3d6c7f6336b"


def symbol_entry(
    symbol: str,
    *,
    is_open: bool = True,
    suspended: bool = False,
    market: str = "synthetic_index",
    trade_count: int = 1_000,
) -> dict[str, Any]:
    return {
        "exchange_is_open": int(is_open),
        "is_trading_suspended": int(suspended),
        "market": market,
        # On active_symbols this is a price increment; on a tick it is a number of decimals.
        "pip_size": 0.0001,
        "subgroup": "synthetics",
        "submarket": "random_index",
        "trade_count": trade_count,
        "underlying_symbol": symbol,
        "underlying_symbol_name": f"Test index {symbol}",
    }


DEFAULT_ACTIVE = [symbol_entry("R_50"), symbol_entry("R_75"), symbol_entry("R_100")]


class FakeConnection:
    def __init__(self, server: "FakeDeriv") -> None:
        self.sent: list[dict[str, Any]] = []
        self.closed = False
        self.subscribed: list[str] = []
        self._server = server
        self._inbox: asyncio.Queue[str | Exception] = asyncio.Queue()
        self._epoch = 1_796_983_786

    # --- what the client calls ---

    async def send(self, message: str) -> None:
        if self.closed:
            raise ConnectionError("connection is closed")
        request = json.loads(message)
        self.sent.append(request)
        echo = {"echo_req": request, "req_id": request.get("req_id")}
        if "active_symbols" in request:
            self._reply(
                {**echo, "msg_type": "active_symbols", "active_symbols": self._server.active}
            )
        elif "ticks" in request:
            if self._server.subscribe_error is not None:
                code, text = self._server.subscribe_error
                self._reply({**echo, "msg_type": "ticks", "error": {"code": code, "message": text}})
            else:
                wanted = request["ticks"]
                self.subscribed = [wanted] if isinstance(wanted, str) else list(wanted)
        elif "forget" in request:
            self._reply({**echo, "msg_type": "forget", "forget": 1})

    async def recv(self) -> str:
        item = await self._inbox.get()
        if isinstance(item, Exception):
            raise item
        return item

    async def close(self) -> None:
        self.closed = True

    # --- what a test does to it ---

    def tick(self, symbol: str, quote: float, *, pip_size: int = 4) -> dict[str, Any]:
        """Push one tick, shaped like the real thing. Returns the tick object that was sent."""
        self._epoch += 1
        tick = {
            "ask": round(quote + 0.01, pip_size),
            "bid": round(quote - 0.01, pip_size),
            "epoch": self._epoch,
            "id": SUBSCRIPTION_ID,
            "pip_size": pip_size,
            "quote": quote,
            "symbol": symbol,
        }
        self._reply(
            {
                "echo_req": {"ticks": self.subscribed, "subscribe": 1, "req_id": 2},
                "msg_type": "tick",
                "req_id": 2,
                "subscription": {"id": SUBSCRIPTION_ID},
                "tick": tick,
            }
        )
        return tick

    def push(self, message: dict[str, Any] | str) -> None:
        self._reply(message)

    def drop(self) -> None:
        """The network goes away: the next read fails."""
        self._inbox.put_nowait(ConnectionError("connection lost"))

    @property
    def calls(self) -> list[str]:
        """The name of each call made, in order."""
        extras = ("req_id", "subscribe")
        return [next(key for key in request if key not in extras) for request in self.sent]

    def _reply(self, message: dict[str, Any] | str) -> None:
        self._inbox.put_nowait(message if isinstance(message, str) else json.dumps(message))


class FakeDeriv:
    def __init__(self, active: list[dict[str, Any]] | None = None) -> None:
        self.active = DEFAULT_ACTIVE if active is None else active
        self.connections: list[FakeConnection] = []
        self.attempts = 0
        self.refusing = False
        self.subscribe_error: tuple[str, str] | None = None
        self.urls: list[str] = []

    async def connect(self, url: str) -> FakeConnection:
        self.attempts += 1
        self.urls.append(url)
        if self.refusing:
            raise OSError("network is unreachable")
        connection = FakeConnection(self)
        self.connections.append(connection)
        return connection

    @property
    def latest(self) -> FakeConnection | None:
        return self.connections[-1] if self.connections else None

    def subscribed(self, connection_number: int = 1) -> bool:
        """True once the client has subscribed on its nth connection."""
        if len(self.connections) < connection_number:
            return False
        return bool(self.connections[connection_number - 1].subscribed)
