"""A memory to start from: `make fastforward` writes it, and an empty memory loads it at startup.

The public site cannot run the command, and its disk is wiped on every deploy, so the seed is
committed with the code. Everything in it is synthetic.
"""

import asyncio
import json
from pathlib import Path

from app.learning.memory import MemoryRecord, MemoryStore

VERSION = 1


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
    text = await asyncio.to_thread(_read, path)
    if text is None:
        return 0
    document = json.loads(text)
    records = [MemoryRecord.model_validate(r) for r in document["records"]]
    await memory.save_many(records)
    return len(records)
