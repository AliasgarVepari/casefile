# Casefile

Demo AI fraud and risk investigator for an online trading platform. Scope, milestones and
acceptance criteria live in [PROJECT_BRIEF.md](PROJECT_BRIEF.md): read it before any non-trivial
change. Current state: M0 to M4 done (scaffold, event backbone, market data, scenarios and ground
truth, detection); M5 (agent) onwards not started.

## Commands

| Command | What it does |
|---|---|
| `make dev` | Backend on :8000 and Vite on :5173, both with reload. Open http://localhost:5173 |
| `make run` | Build the frontend and serve everything from the backend on :8000 (production shape) |
| `make test` | Ruff, pytest, `tsc`, vitest. Must pass with no network and no API key |
| `make fmt` | Auto-fix and format Python |
| `make eval` | Offline scorecard. Not implemented until M7 (exits 1 until then) |

Single test: `cd backend && uv run pytest tests/test_health.py::test_health_reports_ok`,
or `cd frontend && npx vitest run src/App.test.tsx`.

Add dependencies with `cd backend && uv add <pkg>` or `cd frontend && npm install <pkg>`.

## Layout

- `backend/app/` — FastAPI app. Settings in `app/config.py`, read from env vars.
  - `domain` — event envelope and payload models, accounts, ticks, sortable IDs, `Clock`.
  - `bus` — `EventBus` protocol, in-memory implementation, topic definitions.
  - `store` — SQLite through SQLAlchemy (async): event log, account profiles, recent ticks,
    the bus writers.
    Not in the brief's layout; added so persistence has one home.
  - `market` — live tick client (`deriv.py`), random-walk fallback, `MarketFeed` (switches
    between them) and the price book.
  - `simulator` — population, world state, background traffic, and `actions.py` (the events a
    customer can cause, shared by traffic and scenarios).
    - `scenarios/` — F1 to F5 and D1 to D4 as scripts of timed steps (`fraud.py`,
      `lookalikes.py`), the catalogue, and the director that starts them (on request via
      `POST /api/scenarios/{id}/inject`, or at random) and reserves their accounts.
    - `ground_truth.py` — the answers. Only the scorecard (M7) may read it.
  - `runtime.py` — builds the world and owns its background tasks; started by the app lifespan.
  - `detection` — `Detector` (rules R1 to R5 in `rules.py`, a rolling `History` in event time,
    deduplication), `DetectionConfig` (every threshold and window), and the bus `worker.py`.
    Flags go out on the `FLAGS` topic and into the `flags` table; `GET /api/flags` lists them.
  - `agent`, `cases`, `scoring` — empty until their milestones.
- `backend/tests/` — pytest.
- `frontend/` — React, Vite, TypeScript (strict). Tests sit next to the code as `*.test.tsx`.
- The backend serves `frontend/dist` as static files when it exists. In dev, Vite proxies
  `/api` and `/metrics` to the backend, so the browser is always same-origin.

## Rules that must not be broken

1. All customer data is synthetic. Never use, scrape or imitate real customer data. Generated
   names must be obviously fictional.
2. No Deriv branding: no logos, brand colours or wording implying endorsement. The footer text is
   fixed in `frontend/src/constants.ts` and pinned by a test.
3. The agent only recommends. A simulated action happens only after a human clicks approve.
4. Every case file finding cites real event IDs. Enforce this in validator code, not by trusting
   the model.
5. Label honestly: a recorded investigation is shown as "recorded run", simulated prices as
   "simulated prices".
6. No secrets in the repo or the frontend. Keys come from env vars. Commit `.env.example` only.
7. Do not deploy, push to a remote or spend money without asking the owner first.

Ground-truth isolation: `detection` and `agent` must never import anything from `app.simulator`
or mention `ground_truth`, and `bus`, `store`, `domain` and `market` must not carry it.
`tests/test_isolation.py` enforces this, including indirect imports. Ground-truth records are
written straight to their own table, never published on the bus.

## Decisions made by the owner

- LLM: Google Gemini on the free tier, model `gemini-4-hydrogen` (chosen 8 Dec 2026; this
  overrides the brief's Anthropic default). No paid LLM usage. Free-tier daily request limits
  are per project and only visible in AI Studio, so `DAILY_INVESTIGATION_BUDGET` must fit them
  and a 429 from the provider must fall back to replay mode, labelled as a recorded run.
- Investigation queue (chosen 12 Dec 2026): high and medium flags are investigated
  automatically; low flags wait in the queue until a visitor opens one or there is spare budget.

## Conventions

- Test-driven: write the failing test first, especially for rules, the validator and scenarios.
- Tests never call a paid API or the network. Use the fake LLM client.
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
  `PRICE_FEED=simulated`. A conftest guard fails any test that opens a real connection.
- After each milestone, report what was built, how it was verified and what is missing.
