# Casefile

Demo AI fraud and risk investigator for an online trading platform. Scope, milestones and
acceptance criteria live in [PROJECT_BRIEF.md](PROJECT_BRIEF.md): read it before any non-trivial
change. Current state: M0 to M9 done (scaffold, event backbone, market data, scenarios and ground
truth, detection, agent, UI, review and scorecard, demo hardening, write-up, deploy), and
M10 to M15 of `docs/design.md` (memory, fast-forward, scenario levels, playbooks and the
console, rule proposals, recordings), pushed and deployed. The
site is live at https://casefile-jxrp.onrender.com. The README is written for the hackathon reviewer; `docs/architecture.md` holds the
detail and the design decisions. Keep both current when behaviour changes. `docs/ai-build-log.md` lists which AI tools built the project and what each did (the hackathon asks for it): add to it when a new tool is used. A `GEMINI_API_KEY` is in the local, git-ignored `.env`, so `make dev` / `make run` use
the real model. Its project is on the paid tier, so live requests cost money.

## Commands

| Command | What it does |
|---|---|
| `make dev` | Backend on :8000 and Vite on :5173, both with reload. Open http://localhost:5173 |
| `make run` | Build the frontend and serve everything from the backend on :8000 (production shape) |
| `make test` | Ruff, pytest, `tsc`, vitest. Must pass with no network and no API key |
| `make record` | Records levels 1 and 2 (F, D and H; or `CODES="F1 D4"`) with the real model for replay mode, consulting the seed memory; keeps a run only if the model got it right, checks it replays offline, then writes it. Costs money (all seventeen: $1.55 on 22 Dec 2026, six H scenarios not kept; stops at `MAX_USD`, default $1.85): ask the owner first |
| `make fmt` | Auto-fix and format Python |
| `make fastforward` | A simulated week (`DAYS=7`) of scenarios in about 15 s, each case reviewed by the simulated reviewer, written to the memory seed `backend/app/learning/seed/memory.json`. Free with the baseline; `AGENT=live` costs money (stops at `MAX_USD`): ask the owner first |
| `make eval` | Offline scorecard from a fixed seed, no-model baseline (about 2 s). `make eval AGENT=live` uses the real model and costs money (the full run: 150 requests, about $3.60 and 23 minutes on 12 Dec 2026): ask the owner first |

Single test: `cd backend && uv run pytest tests/test_health.py::test_health_reports_ok`,
or `cd frontend && npx vitest run src/App.test.tsx`.

Add dependencies with `cd backend && uv add <pkg>` or `cd frontend && npm install <pkg>`.

## Layout

- `backend/app/` — FastAPI app. Settings in `app/config.py`, read from env vars.
  - `domain` — event envelope and payload models, accounts, ticks, sortable IDs, `Clock`.
  - `bus` — `EventBus` protocol, in-memory implementation, topic definitions.
  - `store` — SQLite through SQLAlchemy (async): event log, account profiles, recent ticks,
    flags, case files, simulated actions (`actions.py`: holds and restrictions applied on
    approval; events are never edited), the bus writers.
    Not in the brief's layout; added so persistence has one home.
  - `market` — live tick client (`deriv.py`), random-walk fallback, `MarketFeed` (switches
    between them) and the price book.
  - `simulator` — population, world state, background traffic, and `actions.py` (the events a
    customer can cause, shared by traffic and scenarios).
    - `scenarios/` — F1 to F5 and D1 to D4 (level 1, `CATALOGUE`) as scripts of timed steps
      (`fraud.py`, `lookalikes.py`); levels 2 and 3 (H1 to H8 graded wrongly by the rules, X1 to
      X5 flagged by none) in `misgraded.py` and `unflagged.py`, described in `levels.py`
      (`SCENARIOS` holds all three). The director starts them (on request via
      `POST /api/scenarios/{id}/inject`, or at random), reserves their accounts, and moves the
      run up a level after `SCENARIO_LEVEL_AFTER` scenarios; it offers the current level and
      below. Evaluation, fast-forward and recordings use level 1 only.
      `recorded.py`: a recorded scenario (files in `recorded/`) replays its exact events on
      private accounts with new IDs, times, devices, addresses and instruments.
    - `ground_truth.py` — the answers. Only `scoring` (and the runtime that writes them) may
      read it.
  - `runtime.py` — builds the world and owns its background tasks. `world_reset.py`
    (`WorldKeeper`) starts it from the app lifespan and replaces it every 6 hours or once the
    database passes 200 MB; the daily budget, metrics and inject limit outlive a world.
  - `metrics.py` — Prometheus counters at `GET /metrics` (events, flags, investigations by
    outcome and mode, durations, tokens, resets).
  - `detection` — `Detector` (rules R1 to R5 in `rules.py`, a rolling `History` in event time,
    deduplication), `DetectionConfig` (every threshold and window), and the bus `worker.py`.
    Flags go out on the `FLAGS` topic and into the `flags` table; `GET /api/flags` lists them.
    Rules approved from proposals (N1 and on) are data: `language.py` (the rule language and
    `check_definition`, the only way a definition gets in) and `data_rules.py` (runs them; a
    rule in dry run only records what it would flag). Any rule can be switched off.
  - `agent` — the investigator. `tools.py` (six read-only tools; each returns event IDs and a
    one-line trace summary), `prompts.py` (system prompt, `submit_case_file` schema, the opening
    message built only from the flag's code-generated fields), `loop.py` (`Investigator`: 12
    tool calls, 120 s, one repair attempt), `validator.py` (checks every cited event in plain
    code), and `llm/`: the provider-neutral interface, `gemini.py` (the site's own model),
    `openai_responses.py`, `claude.py` and `deepseek.py` (for visitors' keys only; `sdk.py`
    holds what the `anthropic` and `openai` SDKs share), `fake.py` (`ScriptedLLM`,
    used by every test), `throttle.py` (our per-minute request cap) and `replay.py`
    (`ReplayLLM`: finds a recording in `agent/recordings/` by the flag's signature, never by
    scenario, maps recorded IDs and values to current ones through the tool results, and
    replays the recorded turns translated; anything else raises `NotRecorded`).
  - `learning` — what outlives worlds, in `learning.db` (`db.py`; `docs/design.md` holds the plan,
    rule proposals still to come). `features.py` (a flag's features, computed by code),
    `similarity.py` (weights per rule), `memory.py` (`MemoryStore`; `MemoryLookup` behind the
    `find_similar_cases` tool), `writer.py` (remembers finished cases and reviews from the
    `CASES` topic), `playbooks.py` (versioned lessons per rule and a general playbook,
    `check_lesson`, the prompt section), `drafts.py` (`LessonDrafter`: an AI lesson draft for
    each rejected case, with a snapshot of what it was shown), `changes.py` (the change log),
    `seed.py`. Rule proposals (M14): `collected.py` (every event, account and case outcome,
    capped, for proposals and backtests), `rules.py` (`RuleStore`: every rule's versions and
    mode, dry-run hits), `backtest.py` (replays the collected events through the `Detector`
    before and after a change; fraud is known only from decided cases), `explore.py` (the
    proposer's read-only views) and `proposals.py` (a round: the model explores, tests and
    submits; code checks and backtests each change; waiting proposals are merged, conflicts
    stated; the trigger schedule). Blind like `detection` and `agent`. The live investigator must call the memory
    tool before submitting and gets the playbooks in its prompt. Recordings and their replays
    consult the committed seed as a `FrozenMemory` and have no playbooks, so after
    `make fastforward` rewrites the seed, run `make record` again.
  - `console` — `Console` (built once in the app's lifespan, given to every world: playbooks,
    drafts, settings, rules, collected data, proposals, change log; approving a proposed change
    applies it here) and `settings.py` (every setting the console can change, its
    range and how it applies to a running world; overrides live in `learning.db`).
  - `cases` — `queue.py`: one case file per flag; high and medium investigated on arrival, two
    at a time; low ones on `POST /api/cases/{id}/investigate`. `GET /api/cases` lists them.
    Case models live in `domain/cases.py`. `review.py`: approve / reject
    (`POST /api/cases/{id}/review`); only an approval applies the recommended action. Every case
    change goes through `InvestigationQueue.modify`, which re-reads the case under one lock.
    `agents.py`: who investigates. A flag with a recording is replayed (free); otherwise the
    live model, while the `DailyBudget` lasts and the provider has not refused in the last
    10 minutes. Otherwise the case waits and the page says why.
    `visitor_keys.py` (`VisitorKeys`): model keys that visitors lend the site, held in memory
    only and tied to their open stream. While one is connected it is used before the site's
    own key and outside the daily budget. A key is for one of the providers in
    `runtime.visitor_models` (Gemini, OpenAI, Anthropic, DeepSeek).
  - `scoring` — `scorecard.py` (`score()`: every measure defined in its docstring, shared by the
    live panel and the evaluation), `live.py` (`GET /api/scorecard`), `evaluate.py` (`make eval`:
    seeded scenarios on a simulated clock; `EVAL_SEED` is used nowhere else and thresholds are
    never tuned against it), `baseline.py` (the no-model investigator `make eval` uses by default),
    `record.py` (`make record`), `fastforward.py` (`make fastforward`) and `reviewer.py` (the
    simulated reviewer, used only by fast-forward: decides from the answer key, writes its
    reason from the case's features). `learning/seed.py` loads the committed seed into an
    empty memory at startup.
  - `api/` — one router per resource. `stream.py` is `GET /api/stream`, server-sent events
    (status every 2 s, events, ticks, case changes, then `reset` when the world ends; with
    `quiet=true`, the console's, status and cases only), capped at `STREAM_MAX_CLIENTS`; `events.py` serves event lookups for evidence; `guards.py`
    (`InjectLimit`: one inject per visitor every 20 s, six a minute overall);
    `model_key.py` (`PUT` / `DELETE /api/model-key/{visitor}`: lend or delete a visitor's key;
    no response ever repeats the key); `console.py` (`/api/console`: settings, playbooks,
    lesson drafts, memory, rules, backtests, proposals, change log; no login, by the owner's
    decision).
- `backend/tests/` — pytest.
- `frontend/` — React, Vite, TypeScript (strict), plain CSS. Tests sit next to the code as
  `*.test.tsx` (a fake `EventSource` drives `App.test.tsx`). `Root.tsx` picks the live view or,
  at `/console`, the console (`console/`: Zustand for page state in `store.ts`, TanStack Query
  for server data in `queries.ts`; lesson queue, playbooks, memory, settings, change log).
  - `live.ts` — one reducer for everything the stream sends; `format.ts` — every label that must
    stay honest (price source, "Recorded run" and the other case modes); `types.ts` mirrors the
    backend models; `components/` — top bar, feed, queue, case file (with the review
    controls), evidence, inject menu, scorecard panel. On a `reset` message the page shows why
    and reloads (`reload.ts`). `visitor.ts` (the page's random visitor ID and the key kept in
    session storage), `modelKey.ts` (lends the key again each time the stream opens) and
    `components/ModelKey.tsx` (the panel that says what lending costs, with "Delete my key").
- The backend serves `frontend/dist` as static files when it exists (`FrontendFiles` in
  `main.py`: the page is revalidated, hashed assets cached for good). In dev, Vite proxies
  `/api` and `/metrics` to the backend, so the browser is always same-origin.

## Rules that must not be broken

1. Removed by the owner on 21 Dec 2026: real customer data may now be used. (Number kept so the
   rule numbers below stay the same.)
2. No Deriv branding: no logos, brand colours or wording implying endorsement. The footer text is
   fixed in `frontend/src/constants.ts` and pinned by a test.
3. The agent only recommends. A simulated action happens only after a human clicks approve.
4. Every case file finding cites real event IDs. Enforce this in validator code, not by trusting
   the model.
5. Label honestly: a recorded investigation is shown as "recorded run", simulated prices as
   "simulated prices".
6. No secrets in the repo or the frontend. Keys come from env vars. Commit `.env.example` only.
   The one exception is a key a visitor types in for themselves: it stays in their browser tab
   and the server's memory, and must never be logged, stored, or put in any response or error.
7. Do not deploy, push to a remote or spend money without asking the owner first.

Ground-truth isolation: `detection`, `agent` and `learning` must never import anything from `app.simulator`
or mention `ground_truth`, and `bus`, `store`, `domain` and `market` must not carry it.
`tests/test_isolation.py` enforces this, including indirect imports. Ground-truth records are
written straight to their own table, never published on the bus.

## Decisions made by the owner

- LLM: Google Gemini, model `gemini-4-hydrogen` (chosen 8 Dec 2026; this overrides the
  brief's Anthropic default). Started on the free tier; its limit turned out to be 20 requests a
  day (measured 12 Dec 2026 from the provider's 429), too few for a full live `make eval`
  (150 requests). On 12 Dec 2026 the owner moved to the paid tier: $1.50 / $7.50 per
  million input / output tokens, the defaults in `config.py`. Paid usage still needs the
  owner's go-ahead each time (rule 7). Rate limits are per project and shown in AI Studio, so
  `DAILY_INVESTIGATION_BUDGET` must fit them and a 429 from the provider must fall back to
  replay mode, labelled as a recorded run.
- Investigation queue (chosen 12 Dec 2026): high and medium flags are investigated
  automatically; low flags wait in the queue until a visitor opens one, or are investigated by
  themselves while more than half the day's budget is left (`SPARE_BUDGET_SHARE`).
- Model time limits (chosen 12 Dec 2026): 60 s per model request and 120 s per investigation,
  overriding the brief's 60 s. In the first live runs the turn that writes the case file took
  14 to 22 s and three runs timed out at 30 s / 60 s.
- Replay mode (chosen 12 Dec 2026): a recorded investigation cannot be pasted onto a fresh
  scenario run, since amounts, counts and payouts differ every run. In replay mode an injected
  scenario is a recorded one instead: its exact events are played again with new IDs and times,
  and the investigation recorded with them is replayed onto them. Claims then match the
  evidence, and the validator still checks every ID. One recording per scenario (F1 to F5,
  D1 to D4); recording them live was approved up to $2. M15 (owner's go-ahead, 22 Dec 2026):
  levels 1 and 2 recorded again with memory for $1.55; H1 to H5 and H8 were not kept, since
  Gemini agreed with the rules' wrong grading twice each.
- Hosting (chosen 12 Dec 2026): Render's free tier, from `render.yaml`, built from the
  Dockerfile. It sleeps after 15 minutes without visitors and takes about a minute to wake,
  too long for a reviewer to wait (owner, 13 Dec 2026), so an AWS Lambda in the owner's account
  (`ops/keep_awake_lambda.py`) opens `/api/health` every 10 minutes. Set up 14 Dec 2026 in
  region ap-south-1: function `casefile-keep-awake`, role `casefile-keep-awake-role` (logs
  only), EventBridge rule `casefile-keep-awake-every-10-min`. If the site's address changes,
  update `URL` in that file and the function's code.
  Koyeb and Railway were considered and not chosen; Hugging Face no longer runs Docker apps on
  free accounts.
  The public site has no `GEMINI_API_KEY`:
  replay mode only, $0. The repository is public at github.com/AliasgarVepari/casefile.
  Render reads it by its public URL (GitHub is not connected), so a push does not redeploy:
  open the `casefile` Blueprint in the Render dashboard, click Manual sync and approve.
  `TRUSTED_PROXIES` is 3 there: with 1 or 2 the inject limit keyed on a proxy address that
  changes between requests (tested on the live site, 13 Dec 2026).
- Daily budget (chosen 12 Dec 2026): `DAILY_INVESTIGATION_BUDGET` = 50 live investigations a
  day (about $3.50 at $0.07 each), overriding the brief's 150. Replay mode after that.
- Visitors' own keys (chosen 13 Dec 2026): the public site stays in recorded mode unless a
  visitor enters their own Gemini key. While that visitor's page is connected the whole site is
  live on it: scenarios are generated, and every new high or medium flag is investigated with
  their key (low flags only when someone asks). The browser keeps the key until the tab closes,
  and the panel has a "Delete my key" button. Added by the assistant and not yet confirmed by
  the owner: one key pays for at most 50 investigations (`VISITOR_KEY_INVESTIGATIONS`) and is
  then dropped, so a tab left open cannot spend without limit.
- Providers for visitors' keys (owner's request, 14 Dec 2026): Gemini, OpenAI, Anthropic and
  DeepSeek. The site's own key stays Gemini. Models chosen by the assistant, each a setting with
  its list prices (read 14 Dec 2026): `gpt-6.2-sol`, `claude-opus-5-5`, `deepseek-flash`. Only
  Gemini has been run with a real key; the page, README and architecture notes say so, and must
  keep saying so until the others are run (it costs money: ask the owner).
- Real customer data (owner's decision, 21 Dec 2026): rule 1, "all customer data is synthetic",
  is removed so real data can be brought in. The simulator, the public demo and the footer stay
  synthetic until that is built.

## Conventions

- Test-driven: write the failing test first, especially for rules, the validator and scenarios.
- Tests never call a paid API or the network. Use the fake LLM client (`ScriptedLLM`; an honest
  scripted investigator is in `tests/agent_support.py`). Test settings force
  `gemini_api_key=None`.
- Text from the world (display names, payloads) reaches the model only inside tool results,
  never in the system prompt or the opening message. Keep tool summaries free of it too.
  `tests/test_prompt_injection.py` checks this. The exceptions are a playbook lesson, which a
  person wrote or approved and `check_lesson` checked (no IDs, fingerprints, addresses or names),
  and an approved rule's name, description and conditions, which `check_definition` checked.
- A rule definition describes a pattern, never a customer: fingerprints, addresses, countries,
  symbols and accounts can be counted (`distinct`), never tested. Backtest figures come from
  code only; the AI's own numbers are never shown as statistics.
- Gemini goes through `google-genai`'s Interactions API in stateless mode (`store=False`); the
  model's steps are sent back unchanged. The SDK's own retries are off: a 429 is final and the
  case becomes `rate_limited`. The SDKs and FastAPI's test client use `httpx2`, not `httpx`.
- Every model client sends the model's own output back unchanged and only appends to history:
  OpenAI, Anthropic and DeepSeek all drop or reject reasoning whose earlier context was edited.
  Re-read the provider's guide before changing a client; each file names the pages it follows.
- Small commits straight to `main`, each leaving `make test` green.
- Thresholds and time windows live in config, not in rule code.
- Anything that needs the time or randomness takes a `Clock` and a `random.Random`. Never call
  `datetime.now()` or the `random` module directly in simulator, detection or agent code, and
  never pick randomly from a `set` (its order changes between runs). The fixed-seed evaluation
  depends on this.
- Bus consumers subscribe before producers start. Consumers that must see everything (stores,
  detection) are lossless subscribers; browsers are lossy ones.
- Events are immutable and append-only. Later state changes (a held withdrawal) are stored
  separately, never by editing an event.
- Money is USD as floats rounded to cents. Enough for synthetic data; say so in the write-up.
- The SQLite file is wiped on every start: each run is a new world.
- Market data is read-only. The tick client may only send `active_symbols`, `ticks` and
  `forget` (a test pins this). Re-read https://developers.deriv.com/llms/ticks.md before
  changing it; `tests/fake_deriv.py` holds message shapes captured from the live API.
- Rules are loose on purpose: each also flags its look-alike, graded low; the full fraud pattern
  is high. One open flag per rule and account group; a more severe finding supersedes the open
  flag. Check rule changes against background traffic too (`tests/test_detection_scenarios.py`),
  not just hand-built sequences.
- Scenario events must look exactly like ordinary ones: same `Actions`, no marker in the payload.
  A scenario's accounts are reserved while it runs, so background traffic does not blur its pattern.
- Tick epochs are Deriv's server time and event times are this machine's; they can differ by a
  second or so. Pad market-context windows by a few seconds.
- Every tick carries `source` ("live" or "simulated"). Anything that shows or reasons about a
  price must carry that label through. The price book only offers symbols priced by the feed
  currently in charge.
- Tests and anything that must be repeatable (the fixed-seed evaluation) run with
  `PRICE_FEED=simulated`. A conftest guard fails any test that opens a real connection,
  WebSocket or HTTP.
- After each milestone, report what was built, how it was verified and what is missing.
- Recordings must match the code that replays them. After changing a scenario, a tool, a tool
  result's shape, the prompt or the flag reasons, run `make record` again (ask the owner: it
  costs money). `tests/test_recordings.py` replays every committed recording offline and fails
  when the events or tool results no longer match; a changed prompt it cannot notice.
