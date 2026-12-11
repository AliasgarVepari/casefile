from collections.abc import Iterator
from typing import Any

import pytest
import websockets

from tests.helpers import FakeClock


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Tests never reach the real price feed. One that tries fails, even if the code retried."""
    attempts: list[str] = []

    def refuse(url: str, *_args: Any, **_kwargs: Any) -> None:
        attempts.append(url)
        raise OSError("tests must not open network connections")

    monkeypatch.setattr(websockets, "connect", refuse)
    yield
    assert attempts == [], f"a test tried to open {attempts[0]}"
