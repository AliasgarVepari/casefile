"""Sortable unique IDs: a prefix, a millisecond timestamp and a random tail.

Same idea as a ULID, shortened because these IDs are read by people and quoted by the model.
IDs from one generator always sort in the order they were made.
"""

import random

from app.domain.clock import Clock, utcnow

# Crockford base32: text sorts the same way as the numbers it encodes.
_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_TIME_CHARS = 10  # 50 bits of milliseconds
_TAIL_CHARS = 6
_TAIL_LIMIT = 32**_TAIL_CHARS


def _encode(value: int, length: int) -> str:
    chars = []
    for _ in range(length):
        value, digit = divmod(value, 32)
        chars.append(_ALPHABET[digit])
    return "".join(reversed(chars))


class IdGenerator:
    def __init__(self, clock: Clock = utcnow, rng: random.Random | None = None) -> None:
        self._clock = clock
        self._rng = rng or random.SystemRandom()
        self._ms = -1
        self._tail = 0

    def new(self, prefix: str) -> str:
        ms = int(self._clock().timestamp() * 1000)
        if ms > self._ms:
            self._ms = ms
            # Start in the lower half so there is room to count up within the millisecond.
            self._tail = self._rng.randrange(_TAIL_LIMIT // 2)
        else:
            # Same millisecond, or the clock went backwards: keep counting from the last ID.
            self._tail += 1
            if self._tail >= _TAIL_LIMIT:
                self._ms += 1
                self._tail = self._rng.randrange(_TAIL_LIMIT // 2)
        return f"{prefix}_{_encode(self._ms, _TIME_CHARS)}{_encode(self._tail, _TAIL_CHARS)}"
