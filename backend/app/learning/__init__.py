"""What the system learns from its own work: memory of past cases (docs/design.md, section 3).

Learning outlives a world: it lives in its own SQLite file, which a world reset leaves alone.
Like `detection` and `agent`, this package must never know which accounts are fraudulent.
"""
