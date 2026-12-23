# Casefile

Casefile is an AI fraud investigator for online trading platforms, as a working demo. It is for
fraud and risk teams who review alerts by hand.

- **It investigates.** Rules flag suspicious accounts. For each case, an AI agent searches its
  memory for similar past cases, investigates with read-only tools, and writes a case file in
  which every finding cites real events. Code checks each citation.
- **A person decides.** They approve or reject the case file, and nothing happens to an account
  until they approve.
- **It learns from those verdicts.** Each verdict goes into the memory, and the AI turns a
  rejection into a draft lesson for later cases.
- **The rules are dynamic.** From the verdicts and past data, the AI proposes new or changed
  rules, and code backtests them. A person approves every lesson and every rule.

Without the AI, only a list of alerts is left. Lessons and rule proposals need a model key and
are not yet proven with a real model (see [Limitations](#limitations)).

All customers are synthetic and trade on live market prices. Because the simulator knows which
accounts are fraudulent, the app also scores itself: how many fraud runs the rules catch, and how
often the agent names the right pattern or raises a false alarm.

**Live demo: https://casefile-jxrp.onrender.com** (recorded run mode: see
[Replay mode](#replay-mode)).

**Independent demo. All accounts and transactions are synthetic. Not affiliated with Deriv.
Market prices from Deriv's public API.**

## The 30-second demo

1. Open the page. Prices tick across the top, labelled live or simulated. Synthetic customer
   activity scrolls down the left.
2. Click **Inject scenario** and pick **F1 Low-trade cash-out**. A new customer deposits by
   card, places a couple of tiny trades, then asks to withdraw almost everything by bank transfer.
3. The scenario plays out in about 30 seconds. When its withdrawal arrives, rule R1 fires and a
   case appears in the queue in the centre.
4. Open the case. The agent's summary, timeline and findings each cite event IDs. Click an ID to
   see the raw event and find it in the feed. Expand **Agent trace** to see every tool call it
   made, with its timing and token count.
5. Approve it, and the recommended action (for F1, holding the withdrawal) is applied to the
   simulated account. Reject it, and the account is left alone.

Then try a look-alike, such as **D4 Fumbled card**: three failed deposits with the same card.
The rules flag it too, graded low, and the agent should clear it.

Measured on 12 Dec 2026 without a model key: F1's last event came 29.4 s after the inject. The
flag fired 0.05 s later, and the replayed case file was ready almost at once. With the live
model, a case file takes a median 17.5 s after the scenario's last event.

## How it works

```mermaid
flowchart LR
    feed["Deriv public tick feed<br/>(read-only)"] -->|ticks| market["Market feed<br/>live, or simulated if it fails"]
    market --> sim["Simulator<br/>200 synthetic accounts,<br/>background traffic, scenarios"]
    sim -->|events| bus(("Event bus"))
    sim -.->|"answers, kept apart"| truth[("Ground truth")]
    bus --> store[("Event store<br/>SQLite")]
    bus --> rules["Rules R1 to R5"]
    rules -->|flags| queue["Investigation queue"]
    queue --> agent["Agent<br/>live model or recorded run"]
    agent -->|read-only tools| store
    agent --> validator["Validator<br/>(plain code)"]
    validator -->|case file| review["Human review"]
    review -->|approve only| actions["Simulated action<br/>hold / restrict"]
    bus -->|server-sent events| page["Browser"]
    truth --> score["Scorecard"]
    review --> score
```

- **Simulator.** About 200 synthetic accounts produce 2 to 5 events a second: logins, deposits,
  bonuses, trades priced from the live ticks, and withdrawals. Nine scenarios can be injected
  into that traffic. Five are fraud: low-trade cash-out, bonus abuse ring, mirror trading, card
  testing and account takeover. Four are innocent behaviour that resembles them: a lucky winner,
  a household sharing a device, a traveller and a fumbled card. Thirteen harder ones open as the
  run goes on: eight that the rules grade wrongly (an innocent traveller graded high, card testing
  with one card graded low) and five frauds that no rule flags at all. Scenario events look exactly
  like ordinary ones. Which accounts were involved is written to a separate table that only
  the scorecard reads. A test fails if detection or the agent ever imports it.
- **Rules.** Five deterministic rules, one per fraud pattern. Each is deliberately loose, so it
  also flags the matching look-alike, graded low. Telling them apart is the agent's job.
- **Agent.** A tool-calling loop on Google Gemini (`gemini-4-hydrogen`), with six read-only tools
  over the event store: profile, transactions, trades, logins, linked accounts and market
  context. It is limited to 12 tool calls and 120 seconds. It finishes by submitting a case file
  (summary, timeline, findings, typology, innocent explanation, confidence and recommended action).
- **Validator.** Plain code checks every cited event: it must exist and belong to an account in
  the case. If not, the model gets the errors and one chance to repair. After a second failure the
  case goes to a person. The model never sees text from the world (display names, payloads)
  outside tool results, and a test plants a prompt injection in a display name.
- **Memory.** Every finished case is remembered with its verdict and the reviewer's reason. A
  live investigation must first look up the most similar past cases of the same rule (matched by
  code on measurable features, not by text) and weigh them; past cases are context, never
  evidence. Memory outlives world resets. Recorded runs consult it too, as it was seeded, so
  a replay finds the same past cases as its recording did.
  It starts from a seed: `make fastforward` plays a simulated week in seconds, and a simulated
  reviewer, which knows the answers, approves or rejects each case with a reason taken from the
  evidence. Those records are marked as the simulated reviewer's, not a person's.
  This is the first step of a plan to let the system learn without training a model
  ([docs/design.md](docs/design.md)).
- **Playbooks.** Rejecting a case file needs a reason. The AI turns it into a draft lesson, and a
  person approves, edits or rejects it in the console at `/console`. Approved lessons for the
  flag's rule, and general ones, are added to the live investigator's prompt, within a size
  limit. Code refuses a lesson that copies an ID or a customer's name. Every change makes a new
  playbook version that can be restored. The console also holds the settings (budgets,
  scenarios, every detection threshold, applied at once), the memory and a change log. It has
  no login, so anyone who can open the site can change these.
- **Rule proposals.** Every event and case outcome is kept, up to a cap, for the AI to read.
  When its trigger is due (every 30 days by default, or after a number of events or cases), or
  when someone asks in the console, the AI looks for fraud the rules miss and proposes new
  rules, changed thresholds or rules switched off. New rules are written in a small language
  that code checks: it can count fingerprints and accounts but never name one. Code backtests
  every change over what was collected and counts what it would flag, and how much of that a
  person, or only the investigator, has called fraud. A person approves, edits or rejects each
  change; a new rule can run in dry run first, recording what it would flag. Proposals still
  waiting when a new round runs are merged into it, with conflicts stated. The language catches
  four of the five patterns no built-in rule flags; a hedging ring spread over busy symbols it
  cannot single out.
- **Review.** Only a person's approval applies the recommended action, to the simulated
  account. Events are never edited.

More detail, including the design decisions, is in [docs/architecture.md](docs/architecture.md).

## Run it

Needs [uv](https://docs.astral.sh/uv/) and Node 24.15+ or 26+ (uv fetches Python 3.12 itself). No API
key is needed: without one the app runs in replay mode. To use the live model, put a Gemini key
in a local `.env` as `GEMINI_API_KEY` (see [.env.example](.env.example)).

```sh
make dev     # backend on :8000, frontend on :5173, open http://localhost:5173
make test    # lint, type checks and all tests, no network or key needed
make eval    # the offline scorecard from a fixed seed (about 2 s)
make run     # build the page and serve everything from :8000, as the Docker image does
```

The app opens one read-only connection to the public price feed. To run fully offline, set
`PRICE_FEED=simulated`.

## How well it works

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
  fraud run that only a low flag catches. Those now exist as scenario levels 2 and 3, but the
  evaluation has not been run on them yet.
- **The weak numbers are time and cost.** A case file arrives a median 17.5 s after the
  scenario's last event, against 0 s for the baseline. Each case uses about 21,000 tokens, which
  costs about 7 cents.
- **It is one run.** The model is not deterministic, so a second run can differ.

The free tier is not enough for this measurement. It allows this model 20 requests a day, and
the run above made 150.

## Replay mode

A live investigation costs about 7 cents, so a public demo cannot run the model for everyone.
When live runs are unavailable (no key, the day's budget of 50 spent, or the provider refusing
for the last 10 minutes), the app uses recordings instead. Each scenario of levels 1 and 2 was
played with the real model (`make record`, 22 Dec 2026, $1.55 in all). The recording keeps the
scenario's exact events and the model's whole investigation, including its look at past cases.
A run is kept only if the model got it right: all nine of level 1 were on the first try, and
two of the eight level 2 scenarios (see "Level 2" below).

Pasting a recorded case file onto a fresh run would not work: amounts, counts and payouts differ
every run, so its claims would not match the evidence. So in replay mode an injected scenario
is the recorded one. Its events are played again on new accounts, with new IDs, times, devices,
addresses and card fingerprints. The recorded investigation is then replayed onto them: the same
tool calls, and the same answers translated to the new IDs and values. The validator still
checks every cited event, and the page labels these case files "Recorded run". If a tool result
differs from the recording in any other way, the replay stops, and the case goes to the live
model or to a person.

Past cases are part of that check. Recorded investigations consulted the committed seed memory,
and replays consult the same seed, never the site's own memory, so a replay finds the same
past cases its recording did. A replay therefore does not learn from cases decided on the
site since, and has no playbook lessons in its prompt.

**Level 2.** These scenarios are graded wrongly by the rules on purpose: innocent customers
flagged high, fraud flagged low. Recording them was a real test, and the model mostly went
along with the rule. Each scenario was tried twice:

| Scenario | Graded | Truth | Gemini, both tries |
|---|---|---|---|
| H1 to H4 | high | innocent | recommended escalate, hold or restrict |
| H5, H8 | low | fraud | found nothing |
| H6, H7 | low | fraud | named the fraud and held the withdrawal: recorded |

So in replay mode only H6 and H7 of level 2 have a recorded run; the other six wait for a live
model, and the page says why.

**Your own key.** The public site has no model key, so it runs in replay mode. Click **Use your
own model key**, choose the provider and paste an API key to see it live: while your page is
open, injected scenarios are generated fresh and every new high or medium flag on the site is
investigated by the model, billed to your key (at most 50 investigations per key). The key goes
to the server over HTTPS and is held in memory only: never stored, logged or shown to anyone.
Your browser keeps it until the tab closes, and **Delete my key** removes it from both at once.

| Provider | Model | Run here with a real key? |
|---|---|---|
| Google Gemini | `gemini-4-hydrogen` | Yes: every number in this README, about 7 cents an investigation |
| OpenAI | `gpt-6.2-sol` | No |
| Anthropic | `claude-opus-5-5` | No |
| DeepSeek | `deepseek-flash` | No |

The last three are written against each provider's published API and tested against stand-ins
built from the provider's own SDK types. Their key checks were tried against the real services
with a made-up key (all four refuse it). No investigation has been run on them, so their cost,
speed and quality here are unknown, and the page says so.

What replay mode does not do:

- **Market prices are not replayed.** Recorded trades keep their recorded quotes. Anything the
  model said about the market describes the recording, not the prices on screen now.
- **Only eleven scenarios are recorded:** F1 to F5, D1 to D4, H6 and H7. A flag raised by
  background traffic, or a second flag on a scenario that the recording did not have, waits in
  the queue, and the page says why. Level 3 raises no flag, so there is nothing to record.
- **Recorded runs are not timed.** A replay takes no model time, so the live scorecard leaves
  them out of the median time to a case file.
- **The budget is kept in memory.** It counts UTC days and starts again when the server
  restarts.

The world also resets every 6 hours, or once its database passes 200 MB. Every open page is told
why and reloads into the new world.

## Limitations

- **The evaluation is easy.** The level 1 scenarios were written to match the rules, so they
  measure the simulation's consistency more than the agent's skill, and the model never
  disagreed with the rule that fired. Level 2 is the harder test, and so far the model mostly
  agreed with the rule there too: it saw through two of eight (see "Level 2" above), from one
  recording session, not a measured evaluation.
- **One live run.** The model is not deterministic, and the live numbers come from a single run
  of 54 scenarios.
- **Time is compressed.** A scenario plays out in 20 to 40 seconds and the rules look back
  one to five minutes. On a real platform the same patterns take hours or days, and the windows
  would be that long too.
- **The simulation is small and simple.** It has 200 accounts with a handful of behaviour
  profiles, and amounts are USD floats rounded to cents.
- **One process holds everything.** The event bus, the daily budget and the rate limits live in
  memory. Running two copies would give two separate worlds.
- **Replay mode has gaps** (see above): market prices are not replayed, eleven scenarios are
  recorded, and replays consult the seed memory, not the site's.
- **Only Gemini has been run for real.** A visitor's key may also be for OpenAI, Anthropic or
  DeepSeek, but those three clients have only met stand-ins, never the real model.
- **Lesson drafts and rule proposals have not met the real model.** Both are tested only with a
  scripted stand-in. Whether Gemini drafts useful lessons, or finds the level 3 patterns by
  itself, is untested.
- **Backtests know little about fraud.** They count what a change would flag, but whether it was
  fraud is known only where a case on the same accounts was decided. A new rule's matches were
  mostly never investigated, so the backtest shows how much it flags, not how often it is right.
- **Visitors are told apart by connection address.** Behind a proxy, every visitor would share
  one inject allowance until forwarded addresses are handled.

## What a production version would need

This is a demo, not a production system. Going further would take at least the following.

- **Real data and storage.** Read events from the platform's own streams (Kafka, or change data
  capture) instead of a simulator. Move to a durable bus with consumer groups, idempotent
  consumers and replay, and to Postgres with retention rules. Store money as integer minor
  units.
- **Rules owned by the risk team.** Versioned thresholds over real time windows, backtested on
  labelled history before they go live, and monitored for drift.
- **An evaluation worth trusting.** Labelled past cases, adversarial and ambiguous examples, and
  a fixed set rerun on every change to the prompt, the tools or the model. Track agreement with
  human reviewers over time.
- **Data protection.** Redact or tokenise personal data before it reaches a third-party model.
  Agree data processing terms and residency with the provider. Give the agent only the data it
  needs.
- **Real actions, carefully.** Call the platform's own APIs with idempotency keys and a way to
  undo. Require a second approver for strong actions. Keep an audit log of who approved what,
  and when.
- **A real review tool.** Sign-in, roles, assignment, queues by priority, and reviewer decisions
  fed back as labels.
- **Operations.** Shared state (Redis) for budgets and rate limits across instances, tracing,
  alerts on the existing metrics, cost limits per case, and a fallback when the model provider
  is down.

## Built with

**Built with AI.** Claude Code (Claude Opus and Claude Sonnet) wrote the code, tests and
documentation from the owner's brief; every commit names the model that wrote it. The owner set
the scope, made the decisions and approved every spend, push and deploy. Which tool did what is
in the [AI build log](docs/ai-build-log.md). The scope and milestones are in
[PROJECT_BRIEF.md](PROJECT_BRIEF.md).

**Open-source software used.** Backend: Python 3.12, FastAPI, Uvicorn, SQLAlchemy with
aiosqlite (SQLite), Pydantic Settings, websockets, prometheus-client, and the `google-genai`,
`openai` and `anthropic` SDKs; uv, pytest, Ruff and httpx2 for development. Frontend: React,
Vite, TypeScript, TanStack Query and Zustand; Vitest, Testing Library and jsdom for tests. The
diagram above is Mermaid.

**Services.** Google Gemini as the model, Deriv's public API for market prices, Render for
hosting, and an AWS Lambda that keeps the free instance awake.

Independent demo. All accounts and transactions are synthetic. Not affiliated with Deriv.
Market prices from Deriv's public API.
