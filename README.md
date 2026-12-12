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
scenario" button starts any of the nine scenarios. A person approves or rejects each case file;
only an approval applies the recommended action, to the simulated accounts (a held withdrawal, a
restricted account). A scorecard compares the rules and the agent with the simulator's ground
truth, live on the page and offline with `make eval`. Not built yet: recorded runs for when
there is no key, rate limits and the daily budget (M8). The full write-up comes with milestone
M9; the plan is in [PROJECT_BRIEF.md](PROJECT_BRIEF.md).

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

## Evaluation

`make eval` plays each of the nine scenarios six times, in a seeded order, into ordinary
background traffic on a simulated clock, runs the real rules over every event, investigates
every flag, and scores the result against the simulator's ground truth. How each measure is
defined is in [backend/app/scoring/scorecard.py](backend/app/scoring/scorecard.py).

By default the investigator is a no-model baseline that restates the rule that fired (its
typology, and an action graded by severity), so the run is free, repeatable and takes about two
seconds. Latest run:

Seed 41017, 54 scenarios (30 fraud, 24 look-alikes), simulated prices, 11,488 events, flags:
30 high, 24 low. Agent: rules-baseline (no model: each case file restates the rule that fired).
Case outcomes: 54 awaiting review.

| Metric | Result | Out of |
|---|---|---|
| Rule recall | 100% | 30 fraud runs |
| Rule precision | 56% | 54 flags |
| Rule precision, high flags | 100% | 30 high flags |
| Typology accuracy | 100% | 30 case files on fraud runs |
| False-alarm rate on look-alikes | 0% | 20 case files on look-alikes |
| First-pass validation | 100% | 54 case files submitted |
| Median seconds, last scenario event to case file | 0.0 | 30 case files on fraud runs |
| Tokens per case | 0 | 54 investigations |
| Cost per case | $0 (free tier) |  |

Read these numbers with care. The scenarios were written to match the rules, so the rules catch
every fraud run and the baseline's typology is always right: this measures the simulation's
consistency more than any skill. Overall rule precision is low on purpose, because the rules
also flag the innocent look-alikes (graded low) for the agent to clear. The baseline clears them
only because "low" means "no fraud" to it. A real model has to earn the same numbers from the
evidence.

### With the real model: not yet measured

`make eval AGENT=live` runs the same evaluation with `gemini-4-hydrogen`. The first attempt
(12 Dec 2026) did not produce a usable result. The free tier allows this model 20 requests a
day, and an investigation takes about four. Of the 54 cases, 8 reached the model before the
daily limit was spent, and every later case was refused with a 429. Those 8 cases gave 5 case
files:

- All five passed the validator on the first try.
- Two were on look-alikes, and neither recommended anything stronger than `monitor`.
- None was on a fraud run, so the model's typology accuracy and its latency are unknown.
- The cases averaged 12,643 tokens each.

These numbers are too few to mean anything. A full live run needs about 220 requests, which is
eleven days of this quota. It will be done in daily slices or on a larger quota. Until then the
baseline table above is the only complete one.

Independent demo. All accounts and transactions are synthetic. Not affiliated with Deriv.
Market prices from Deriv's public API.
