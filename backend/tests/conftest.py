import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest
import websockets

from tests.helpers import FakeClock


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture(scope="session")
def recordings(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """Recorded scenarios and investigations for F1 and D4, made offline with the scripted
    investigator: (scenario directory, investigation directory)."""
    from app.agent.llm.fake import ScriptedLLM
    from app.scoring.record import record
    from tests.agent_support import honest

    root = tmp_path_factory.mktemp("recordings")
    scenarios, agent = root / "scenarios", root / "agent"
    for code in ("F1", "D4"):
        found = asyncio.run(
            record(
                code,
                ScriptedLLM(honest),
                seed=3,
                scenario_directory=scenarios,
                agent_directory=agent,
            )
        )
        assert found == []
    return scenarios, agent


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Tests never reach the price feed or a model provider. One that tries fails, even if the
    code caught the error and retried.

    HTTP is blocked at the network transports of httpx2 (the httpx successor), which the model
    SDK uses. FastAPI's test client has its own in-process transport, so it still works.
    """
    attempts: list[str] = []

    def refuse(url: str, *_args: Any, **_kwargs: Any) -> None:
        attempts.append(str(url))
        raise OSError("tests must not open network connections")

    def refuse_request(_transport: Any, request: httpx.Request) -> None:
        refuse(str(request.url))

    async def refuse_async_request(_transport: Any, request: httpx.Request) -> None:
        refuse(str(request.url))

    monkeypatch.setattr(websockets, "connect", refuse)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse_request)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse_async_request)
    yield
    assert attempts == [], f"a test tried to open {attempts[0]}"
