"""Guards for a public demo (brief, section 12): one injection per visitor every 20 seconds,
six a minute overall."""

import pytest

from app.api.guards import InjectLimit, visitor_address


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_one_visitor_waits_twenty_seconds_between_injections() -> None:
    clock = Clock()
    limit = InjectLimit(per_ip_interval_s=20, per_minute=6, now=clock)

    assert limit.wait("1.2.3.4") is None
    limit.record("1.2.3.4")
    clock.now += 5
    assert limit.wait("1.2.3.4") == 15
    assert limit.wait("5.6.7.8") is None
    clock.now += 15
    assert limit.wait("1.2.3.4") is None


def test_six_injections_a_minute_overall_whoever_asks() -> None:
    clock = Clock()
    limit = InjectLimit(per_ip_interval_s=20, per_minute=6, now=clock)

    for visitor in range(6):
        assert limit.wait(f"10.0.0.{visitor}") is None
        limit.record(f"10.0.0.{visitor}")
        clock.now += 5
    # 30 s after the first: it leaves the window in another 30 s.
    assert limit.wait("10.0.0.99") == 30
    clock.now += 30
    assert limit.wait("10.0.0.99") is None


def test_zero_turns_a_limit_off() -> None:
    clock = Clock()
    limit = InjectLimit(per_ip_interval_s=0, per_minute=0, now=clock)

    for _ in range(20):
        assert limit.wait("1.2.3.4") is None
        limit.record("1.2.3.4")


def test_old_visitors_are_forgotten() -> None:
    clock = Clock()
    limit = InjectLimit(per_ip_interval_s=20, per_minute=6, now=clock)
    for visitor in range(5):
        limit.record(f"10.0.0.{visitor}")
    clock.now += 61
    limit.wait("10.0.0.99")

    assert limit.visitors == 0


@pytest.mark.parametrize(
    ("hops", "forwarded", "expected"),
    [
        # No proxy trusted: the connection's own address, whatever the header says.
        (0, ["1.2.3.4"], "10.0.0.9"),
        # One proxy that appends the address it saw: the last entry is the visitor.
        (1, ["203.0.113.7"], "203.0.113.7"),
        # A visitor who sends their own header cannot pick their address.
        (1, ["1.2.3.4, 203.0.113.7"], "203.0.113.7"),
        (1, ["1.2.3.4", "203.0.113.7"], "203.0.113.7"),
        # Two proxies: the entry the outer proxy added.
        (2, ["1.2.3.4, 203.0.113.7, 10.1.1.1"], "203.0.113.7"),
        # Fewer entries than proxies: the request did not come the expected way.
        (2, ["203.0.113.7"], "10.0.0.9"),
        (1, [], "10.0.0.9"),
    ],
)
def test_the_visitor_address_comes_from_the_trusted_proxies_only(
    hops: int, forwarded: list[str], expected: str
) -> None:
    assert visitor_address("10.0.0.9", forwarded, trusted_proxies=hops) == expected
