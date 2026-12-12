"""`GET /metrics`: Prometheus counters for events, flags, investigations and model tokens
(brief, section 10), fed by a bus consumer so no other part of the app needs to know."""

import asyncio
import time
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.bus import InMemoryBus
from app.bus.topics import CASES, EVENTS, FLAGS
from app.domain.cases import CaseFile, CaseMode, CaseStatus, TraceEntry
from app.domain.events import Login, new_event
from app.domain.flags import Flag, FlagStatus, RuleId, Severity
from app.domain.ids import IdGenerator
from app.main import create_app
from app.metrics import Metrics, MetricsWorker
from tests.helpers import FakeClock, until
from tests.test_events import LOGIN

START = FakeClock().now


def value(metrics: Metrics, name: str, **labels: str) -> float:
    found = metrics.registry.get_sample_value(name, labels)
    return 0.0 if found is None else found


def a_flag(flag_id: str, rule: RuleId = "R1", status: FlagStatus = "open") -> Flag:
    return Flag(
        flag_id=flag_id,
        rule_id=rule,
        account_ids=["acc_000001"],
        triggering_event_ids=["evt_1"],
        severity=Severity.HIGH,
        reason="A deposit was withdrawn elsewhere.",
        created_at=START,
        status=status,
    )


def a_case(
    status: CaseStatus,
    *,
    seconds: float = 0,
    mode: CaseMode = "live",
    trace: Sequence[TraceEntry] = (),
) -> CaseFile:
    finished = status not in ("queued", "investigating")
    return CaseFile(
        case_id="case_1",
        flag=a_flag("flag_1"),
        status=status,
        created_at=START,
        updated_at=START + timedelta(seconds=seconds),
        mode=None if status == "queued" else mode,
        model=None if status == "queued" else "m",
        trace=list(trace),
        finished_at=START + timedelta(seconds=seconds) if finished else None,
    )


@pytest.mark.anyio
async def test_counts_events_flags_and_finished_investigations() -> None:
    bus = InMemoryBus()
    metrics = Metrics()
    task = asyncio.create_task(MetricsWorker(bus, metrics).run())
    clock = FakeClock()
    ids = IdGenerator(clock)
    turns = [
        TraceEntry(kind="model", name="m", input_tokens=1000, output_tokens=200),
        TraceEntry(kind="model", name="m", input_tokens=500, output_tokens=100),
    ]
    try:
        for _ in range(3):
            await bus.publish(EVENTS, new_event(ids, "acc_000001", clock(), Login(**LOGIN)))
        await bus.publish(FLAGS, a_flag("flag_1"))
        await bus.publish(FLAGS, a_flag("flag_2", rule="R5"))
        # An update to a flag already counted (here: superseded) is not a new flag.
        await bus.publish(FLAGS, a_flag("flag_1", status="superseded"))
        await bus.publish(CASES, a_case("queued"))
        await bus.publish(CASES, a_case("investigating"))
        await bus.publish(CASES, a_case("awaiting_review", seconds=12, trace=turns))
        # A later review is not a second investigation.
        await bus.publish(CASES, a_case("approved", seconds=12, trace=turns))
        await until(
            lambda: value(metrics, "casefile_llm_tokens_total", direction="input", mode="live") > 0
        )
    finally:
        await bus.close()
        await task

    assert value(metrics, "casefile_events_ingested_total") == 3
    assert value(metrics, "casefile_flags_total", rule="R1", severity="high") == 1
    assert value(metrics, "casefile_flags_total", rule="R5", severity="high") == 1
    assert (
        value(metrics, "casefile_investigations_total", outcome="awaiting_review", mode="live") == 1
    )
    assert value(metrics, "casefile_investigations_total", outcome="approved", mode="live") == 0
    assert value(metrics, "casefile_investigation_duration_seconds_count", mode="live") == 1
    assert value(metrics, "casefile_investigation_duration_seconds_sum", mode="live") == 12
    assert value(metrics, "casefile_llm_tokens_total", direction="input", mode="live") == 1500
    assert value(metrics, "casefile_llm_tokens_total", direction="output", mode="live") == 300


def test_metrics_are_served_in_prometheus_text_format(tmp_path: Path) -> None:
    from tests.test_runtime import fast_settings

    with TestClient(create_app(fast_settings(tmp_path))) as c:
        runtime = c.app.state.runtime  # type: ignore[attr-defined]
        deadline = time.monotonic() + 10
        while runtime.writer.events_stored < 20:
            assert time.monotonic() < deadline, "no events"
            time.sleep(0.05)
        response = c.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    text = response.text
    for name in (
        "casefile_events_ingested_total",
        "casefile_flags_total",
        "casefile_investigations_total",
        "casefile_investigation_duration_seconds",
        "casefile_llm_tokens_total",
    ):
        assert name in text
    ingested = next(
        line for line in text.splitlines() if line.startswith("casefile_events_ingested_total ")
    )
    assert float(ingested.split()[1]) >= 20
