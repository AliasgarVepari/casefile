from collections.abc import Callable
from datetime import UTC, datetime

# Anything that needs the time takes a Clock, so tests and the offline evaluation can control it.
Clock = Callable[[], datetime]


def utcnow() -> datetime:
    return datetime.now(UTC)
