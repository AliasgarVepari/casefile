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
flag becomes a case file. An agent (Google Gemini) investigates high and medium flags
with six read-only tools and submits its findings; plain code rejects any finding that cites an
event that does not exist or belongs to another account. Case files are served at `/api/cases`.
One page shows it all live (fed by server-sent events from `/api/stream`): prices labelled live
or simulated, the event feed, the case queue, and the selected case file, where each evidence ID
opens the raw event and a collapsible panel shows every tool call the agent made. An "Inject
scenario" button starts any of the nine scenarios. A person approves or rejects each case file;
only an approval applies the recommended action, to the simulated accounts (a held withdrawal, a
restricted account). A scorecard compares the rules and the agent with the simulator's ground
truth, live on the page and offline with `make eval`. Without a key, or once the day's budget of
live investigations is spent, the app runs in replay mode (below), labelled "Recorded run". The
full write-up comes with milestone M9; the plan is in [PROJECT_BRIEF.md](PROJECT_BRIEF.md).

Time is compressed so a visitor can watch: each scenario plays out in 20 to 40 seconds, and the
detection rules look back over windows of one to five minutes. On a real platform the same
patterns unfold over hours or days, and the windows would be that long too.

## Run it

Needs [uv](https://docs.astral.sh/uv/) and Node 24.15+ or 26+ (uv fetches Python 3.12 itself). No API
key required: without one the app runs in replay mode, so injected scenarios are still
investigated, from recordings. To use the live model, put a Gemini key in a local `.env` as
`GEMINI_API_KEY` (see [.env.example](.env.example)).

```sh
make dev     # backend on :8000, frontend on :5173, open http://localhost:5173
make test    # lint, type-check and all tests, no network needed
```

The app opens one read-only connection to the public price feed. To run fully offline, set
`PRICE_FEED=simulated` (see [.env.example](.env.example)).

`make run` builds the frontend and serves the whole app from the backend on :8000, which is the
shape the Docker image uses.

## Replay mode

A live investigation costs about 7 cents, so a public demo cannot run the model for everyone.
When live runs are unavailable (no key, the day's budget of 50 spent, or the provider refusing
for the last 10 minutes), the app uses recordings instead. Each of the nine scenarios was played
once with the real model (`make record`, $0.43 in all). The recording keeps the scenario's exact
events and the model's whole investigation.

Pasting a recorded case file onto a fresh run would not work: amounts, counts and payouts differ
every run, so its claims would not match the evidence. So in replay mode an injected scenario
is the recorded one. Its events are played again on new accounts, with new IDs, times, devices,
addresses and card fingerprints. The recorded investigation is then replayed onto them: the same
tool calls, and the same answers translated to the new IDs and values. The validator still
checks every cited event, and the page labels these case files "Recorded run". If a tool result
differs from the recording in any other way, the replay stops, and the case goes to the live
model or to a person.

What replay mode does not do:

- **Market prices are not replayed.** Recorded trades keep their recorded quotes. Anything the
  model said about the market describes the recording, not the prices on screen now.
- **Only the nine scenarios are recorded.** A flag raised by background traffic, or a second
  flag on a scenario that the recording did not have, waits in the queue, and the page says why.
- **The budget is kept in memory.** It counts UTC days and starts again when the server
  restarts.

The world also resets every 6 hours, or once its database passes 200 MB. Every open page is told
why and reloads into the new world.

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
| Cost per case | $0 (no model) |  |

Read these numbers with care. The scenarios were written to match the rules, so the rules catch
every fraud run and the baseline's typology is always right: this measures the simulation's
consistency more than any skill. Overall rule precision is low on purpose, because the rules
also flag the innocent look-alikes (graded low) for the agent to clear. The baseline clears them
only because "low" means "no fraud" to it. A real model has to earn the same numbers from the
evidence.

### With the real model

`make eval AGENT=live` runs the same evaluation with `gemini-4-hydrogen` on Gemini's paid tier.
It costs money, about $3.60 for this run. Latest run (12 Dec 2026, 23 minutes):

Seed 41017, 54 scenarios (30 fraud, 24 look-alikes), simulated prices, 11,488 events, flags:
30 high, 24 low. Agent: gemini-4-hydrogen (live model). Case outcomes: 54 awaiting review.
Model requests answered: 150.

| Metric | Result | Out of |
|---|---|---|
| Rule recall | 100% | 30 fraud runs |
| Rule precision | 56% | 54 flags |
| Rule precision, high flags | 100% | 30 high flags |
| Typology accuracy | 100% | 30 case files on fraud runs |
| False-alarm rate on look-alikes | 0% | 20 case files on look-alikes |
| First-pass validation | 100% | 54 case files submitted |
| Median seconds, last scenario event to case file | 17.5 | 30 case files on fraud runs |
| Tokens per case | 20,770 | 54 investigations |
| Cost per case | $0.0672 |  |

What this shows:

- **It works end to end.** Every one of the 54 investigations finished with a case file that
  passed the validator on the first try, so every finding cited real events on the right
  accounts. No request was refused and none timed out.
- **Its judgement matches the baseline exactly.** It named the right typology on all 30 fraud
  runs and cleared all 20 look-alikes it was given. The model reached this from the evidence, but
  it never disagreed with the rule that fired. The scenarios are clean, so this evaluation cannot
  yet show what the model adds. Harder cases would: a look-alike that the rules grade high, or a
  fraud run that only a low flag catches.
- **The weak numbers are time and cost.** A case file arrives a median 17.5 s after the
  scenario's last event, against 0 s for the baseline. Each case uses about 21,000 tokens, which
  costs about 7 cents.
- **It is one run.** The model is not deterministic, so a second run can differ.

The free tier is not enough for this measurement. It allows this model 20 requests a day, and
the run above made 150.

Independent demo. All accounts and transactions are synthetic. Not affiliated with Deriv.
Market prices from Deriv's public API.
