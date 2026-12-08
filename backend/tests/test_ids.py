import random

from app.domain.ids import IdGenerator
from tests.helpers import FakeClock


def test_ids_carry_their_prefix_and_are_unique(clock: FakeClock) -> None:
    ids = IdGenerator(clock)

    made = [ids.new("evt") for _ in range(10_000)]

    assert all(i.startswith("evt_") for i in made)
    assert len(set(made)) == len(made)


def test_ids_sort_in_creation_order_within_one_millisecond(clock: FakeClock) -> None:
    ids = IdGenerator(clock)

    made = [ids.new("evt") for _ in range(1_000)]

    assert made == sorted(made)


def test_ids_sort_in_creation_order_as_time_passes(clock: FakeClock) -> None:
    ids = IdGenerator(clock)

    made = []
    for _ in range(200):
        made.append(ids.new("evt"))
        clock.advance(0.0137)

    assert made == sorted(made)


def test_ids_stay_ordered_if_the_clock_steps_backwards(clock: FakeClock) -> None:
    ids = IdGenerator(clock)

    first = ids.new("evt")
    clock.advance(-5)
    second = ids.new("evt")

    assert second > first


def test_a_seeded_generator_is_reproducible(clock: FakeClock) -> None:
    a = IdGenerator(clock, random.Random(7))
    b = IdGenerator(clock, random.Random(7))

    assert [a.new("evt") for _ in range(5)] == [b.new("evt") for _ in range(5)]
