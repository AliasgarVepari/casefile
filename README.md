# Casefile

A demo AI fraud and risk investigator for an online trading platform. A simulator streams
synthetic customer activity, deterministic rules flag suspicious accounts, and an LLM agent
investigates each flag and writes a case file with cited evidence for a human to approve or reject.

**Status: work in progress.** Built so far: the event backbone. A simulator generates about 200
synthetic accounts and 2 to 5 events per second of ordinary activity (logins, deposits, trades,
withdrawals), priced from a simulated price feed and stored in SQLite. Not built yet: live market
data, fraud scenarios, detection rules, the agent and the investigation UI. The full write-up
comes with milestone M9; the plan is in [PROJECT_BRIEF.md](PROJECT_BRIEF.md).

## Run it

Needs [uv](https://docs.astral.sh/uv/) and Node 24.15+ or 26+ (uv fetches Python 3.12 itself). No API key required.

```sh
make dev     # backend on :8000, frontend on :5173, open http://localhost:5173
make test    # lint, type-check and all tests, no network needed
```

`make run` builds the frontend and serves the whole app from the backend on :8000, which is the
shape the Docker image uses.

Independent demo. All accounts and transactions are synthetic. Not affiliated with Deriv.
Market prices from Deriv's public API.
