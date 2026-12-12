# Casefile

A demo AI fraud and risk investigator for an online trading platform. A simulator streams
synthetic customer activity, deterministic rules flag suspicious accounts, and an LLM agent
investigates each flag and writes a case file with cited evidence for a human to approve or reject.

**Status: work in progress.** Built so far: the event backbone, market data and the fraud
scenarios. A simulator generates about 200 synthetic accounts and 2 to 5 events per second of
ordinary activity (logins, deposits, trades, withdrawals) and stores it in SQLite. Trades are priced
from live ticks on Deriv's public market data feed; if the feed is unavailable the app switches to
simulated prices and says so. Five fraud patterns and four innocent look-alikes can be played into
that traffic on demand (`POST /api/scenarios/{id}/inject`) and also happen at random a few times an
hour; the simulator records which accounts and events each one involved, for scoring later. Five
deterministic rules watch every event and raise flags, citing the events that triggered them. Each
flag becomes a case file. An agent (Google Gemini, free tier) investigates high and medium flags
with six read-only tools and submits its findings; plain code rejects any finding that cites an
event that does not exist or belongs to another account. Case files are served at `/api/cases`.
One page shows it all live (fed by server-sent events from `/api/stream`): prices labelled live
or simulated, the event feed, the case queue, and the selected case file, where each evidence ID
opens the raw event and a collapsible panel shows every tool call the agent made. An "Inject
scenario" button starts any of the nine scenarios. Not built yet: approve / reject and scoring. The full write-up comes with
milestone M9; the plan is in [PROJECT_BRIEF.md](PROJECT_BRIEF.md).

Time is compressed so a visitor can watch: each scenario plays out in 20 to 40 seconds, and the
detection rules look back over windows of one to five minutes. On a real platform the same
patterns unfold over hours or days, and the windows would be that long too.

## Run it

Needs [uv](https://docs.astral.sh/uv/) and Node 24.15+ or 26+ (uv fetches Python 3.12 itself). No API
key required: without one, flags still become case files but nobody investigates them. To turn
the agent on, put a free Gemini key in a local `.env` as `GEMINI_API_KEY` (see
[.env.example](.env.example)).

```sh
make dev     # backend on :8000, frontend on :5173, open http://localhost:5173
make test    # lint, type-check and all tests, no network needed
```

The app opens one read-only connection to the public price feed. To run fully offline, set
`PRICE_FEED=simulated` (see [.env.example](.env.example)).

`make run` builds the frontend and serves the whole app from the backend on :8000, which is the
shape the Docker image uses.

Independent demo. All accounts and transactions are synthetic. Not affiliated with Deriv.
Market prices from Deriv's public API.
