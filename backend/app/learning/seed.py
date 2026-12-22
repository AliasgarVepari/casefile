"""A memory to start from: `make fastforward` writes it, and an empty memory loads it at startup.

The public site cannot run the command, and its disk is wiped on every deploy, so the seed is
committed with the code. Everything in it is synthetic.
"""

import asyncio
import functools
import json
from pathlib import Path

from app.learning.memory import FrozenMemory, MemoryRecord, MemoryStore

VERSION = 1
# The committed seed. Recorded investigations consulted it, and their replays consult it too,
# whatever MEMORY_SEED_PATH says: run `make record` again after `make fastforward` changes it.
COMMITTED = Path(__file__).resolve().parent / "seed" / "memory.json"


async def export_seed(memory: MemoryStore, path: Path, **about: object) -> int:
    """Write every remembered case to `path`. `about` says how the seed was made."""
    records = await memory.all()
    document = {
        "version": VERSION,
        "about": about,
        "records": [r.model_dump(mode="json", exclude_none=True) for r in records],
    }
    text = json.dumps(document, separators=(",", ":"), sort_keys=True) + "\n"
    await asyncio.to_thread(_write, path, text)
    return len(records)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _read(path: Path) -> str | None:
    return path.read_text() if path.exists() else None


async def load_seed(memory: MemoryStore, path: Path) -> int:
    """Fill an empty memory from the seed. A memory already in use is left alone."""
    if await memory.count() > 0:
        return 0
    records = await asyncio.to_thread(read_seed, path)
    await memory.save_many(records)
    return len(records)


def read_seed(path: Path) -> list[MemoryRecord]:
    """The seed's records; none if there is no seed."""
    text = _read(path)
    if text is None:
        return []
    return [MemoryRecord.model_validate(r) for r in json.loads(text)["records"]]


@functools.cache
def frozen_seed(path: Path = COMMITTED) -> FrozenMemory:
    """The seed as a memory that never changes, for recording and replaying investigations.
    Read once per process: nothing can change it."""
    return FrozenMemory(read_seed(path))
