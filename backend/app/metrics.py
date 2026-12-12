"""Prometheus metrics for `GET /metrics` (brief, section 10).

`Metrics` belongs to the app, so its counters survive a world reset. `MetricsWorker` is one
lossless bus consumer per world: it counts what the bus carries, so no other part of the app
has to know about metrics.

- events ingested;
- flags raised, by rule and severity (an update to a known flag is not a new flag);
- investigations by outcome and mode, counted once when a case leaves `investigating`;
- how long each investigation took, from the update that started it to the one that ended it;
- model tokens by direction and mode.
"""

import asyncio
from datetime import datetime

from prometheus_client import CollectorRegistry, Counter, Histogram

from app.bus.base import EventBus
from app.bus.topics import CASES, EVENTS, FLAGS
from app.domain.cases import CaseFile

# Model calls take seconds; a whole investigation up to the 120 s limit.
DURATION_BUCKETS = (1, 2.5, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180)


class Metrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.events = Counter(
            "casefile_events_ingested",
            "Platform events published by the simulator.",
            registry=self.registry,
        )
        self.flags = Counter(
            "casefile_flags",
            "Flags raised by the detection rules.",
            ["rule", "severity"],
            registry=self.registry,
        )
        self.investigations = Counter(
            "casefile_investigations",
            "Investigations finished, by outcome and mode (live, recorded or scripted).",
            ["outcome", "mode"],
            registry=self.registry,
        )
        self.duration = Histogram(
            "casefile_investigation_duration_seconds",
            "Time from an investigation starting to its outcome.",
            ["mode"],
            buckets=DURATION_BUCKETS,
            registry=self.registry,
        )
        self.tokens = Counter(
            "casefile_llm_tokens",
            "Model tokens used by investigations.",
            ["direction", "mode"],
            registry=self.registry,
        )
        self.world_resets = Counter(
            "casefile_world_resets",
            "Worlds replaced by a new one (every few hours, or when the database grew too big).",
            registry=self.registry,
        )


class MetricsWorker:
    def __init__(self, bus: EventBus, metrics: Metrics) -> None:
        self._metrics = metrics
        self._events = bus.subscribe(EVENTS, name="metrics-events")
        self._flags = bus.subscribe(FLAGS, name="metrics-flags")
        self._cases = bus.subscribe(CASES, name="metrics-cases")
        self._seen_flags: set[str] = set()
        self._started: dict[str, datetime] = {}

    async def run_events(self) -> None:
        async for _ in self._events:
            self._metrics.events.inc()

    async def run_flags(self) -> None:
        async for flag in self._flags:
            if flag.flag_id not in self._seen_flags:
                self._seen_flags.add(flag.flag_id)
                self._metrics.flags.labels(flag.rule_id, flag.severity.value).inc()

    async def run_cases(self) -> None:
        async for case in self._cases:
            self.case_changed(case)

    async def run(self) -> None:
        """All three, until the bus closes."""
        await asyncio.gather(self.run_events(), self.run_flags(), self.run_cases())

    def case_changed(self, case: CaseFile) -> None:
        if case.status == "investigating":
            self._started[case.case_id] = case.updated_at
            return
        started = self._started.pop(case.case_id, None)
        if started is None:
            return  # not an investigation ending: queued, a review, a flag update
        mode = case.mode or "unknown"
        self._metrics.investigations.labels(case.status, mode).inc()
        ended = case.finished_at or case.updated_at
        self._metrics.duration.labels(mode).observe(max(0.0, (ended - started).total_seconds()))
        turns = [entry for entry in case.trace if entry.kind == "model"]
        used_in = sum(turn.input_tokens or 0 for turn in turns)
        used_out = sum(turn.output_tokens or 0 for turn in turns)
        if used_in:
            self._metrics.tokens.labels("input", mode).inc(used_in)
        if used_out:
            self._metrics.tokens.labels("output", mode).inc(used_out)
