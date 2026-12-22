# Design: a fraud investigator that learns

Status: design, agreed with the owner by voice on 21 Dec 2026. Built so far: M10 (memory),
M11 (fast-forward, simulated reviewer, seed), M12 (scenario levels), M13 (playbooks,
lesson drafts, the console), M14 (rules as data, rule proposals), M15 (recordings).
`docs/architecture.md` describes what exists today; this file describes what comes next.

## 1. What changes

Today the rules flag, the AI investigates each flag from scratch, and a person approves or
rejects. Nothing is learned: the hundredth card-testing case is investigated exactly like the
first.

This design adds a loop in which the system gets better with use, without training any model.
The AI reads its own past work and the lessons people have approved, and it proposes changes to
the rules. A person makes every final call.

```mermaid
flowchart LR
    events["Events<br/>(simulator)"] --> rules["Rules<br/>(code, versioned)"]
    rules -->|flags| inv["AI investigator"]
    mem[("Memory<br/>past cases")] -->|memory tool| inv
    pb[("Playbooks<br/>approved lessons")] -->|prompt| inv
    inv -->|case file| human["Reviewer"]
    human -->|verdict + reason| mem
    human -->|rejection| draft["AI drafts a lesson"]
    draft -->|person approves| pb
    events --> collect["Collected data"]
    mem --> collect
    collect -->|trigger| propose["AI proposes rule changes"]
    propose -->|backtest, person approves| rules
```

The pieces, in the order they will be built:

| # | Piece | What it does |
|---|---|---|
| 1 | Memory | Every investigated case is kept with its verdict. A memory tool finds similar past cases. |
| 2 | Fast-forward command and simulated reviewer | Plays weeks of scenarios in minutes, with a simulated reviewer giving verdicts, to fill the memory. |
| 3 | New and hard scenarios | Cases the current rules miss or misgrade, released in levels. Written during development by a Claude Fable 5.2 subagent in Claude Code. |
| 4 | Playbooks and the console | Approved lessons per rule, managed in a library in a new console. |
| 5 | Rules as data and AI rule proposals | The AI proposes new or changed rules from collected data; a person approves. |

Real customer data is allowed now (rule 1 was removed on 21 Dec 2026), but no way of bringing it
in is built yet. For now every piece runs on the simulator (section 9).

## 2. Decisions

| Topic | Decision |
|---|---|
| Who decides | A person, always. The AI proposes lessons and rules; nothing it proposes takes effect until approved. Case approvals work as today. |
| Logins | None. The console is part of the same app, at its own page, with no login (hackathon scope). |
| Memory | Built in-house: a database query and a scoring function. No third-party memory service and no vectors, so case data stays in our own database. |
| Memory tool | The AI must call it in every investigation, before it submits a case file. |
| Playbooks | One per rule, plus one general playbook. Each holds short lessons. |
| Lessons | Drafted by the AI when a reviewer rejects a case; approved, edited or rejected by a person, who can also write their own. Versioned, with rollback. |
| Fast-forward | A command, not a button. Its investigator is the free no-model baseline by default; a model can be chosen per run. |
| Simulated reviewer | Exists only inside fast-forward. |
| New scenarios | Written during development by a Claude Fable 5.2 subagent in Claude Code, as scenario scripts like today's, checked by tests and committed. The app never calls Anthropic. |
| Difficulty levels | The normal run starts easy and moves to harder levels after a set number of scenarios. No button. |
| Rule proposals | Triggered every N days (default 30), or every N total events, reviewed cases or completed cases. The admin picks one in the console. |
| Unreviewed proposals | When a new round runs while proposals are waiting, the AI merges them all into one final proposal. A person only ever sees one. |
| Model inside the app | Google Gemini only, for investigations, lesson drafts and rule proposals (owner, 21 Dec 2026). Visitors' own keys stay as they are. No self-hosted model; Gemini's data retention is an accepted risk for now (section 10). |

## 3. Memory

### What is stored

Every case that finishes investigation becomes a memory record:

- the rule, severity and flag reason;
- the case's measurable features (below), computed by code from the events;
- the AI's typology, recommended action and confidence;
- the reviewer's decision (approve or reject) and reason, once there is one;
- who reviewed it: a person, or the simulated reviewer;
- the model that investigated, and when.

A record is self-contained. It does not point at events, because events belong to one world and
are wiped when the world resets. A past case is context for the AI, never evidence: findings in
a case file must still cite events in the current world, as the validator requires today.

Memory lives in its own SQLite file (`data/learning.db`), which a world reset does not wipe.
Playbooks, rule versions, proposals and console settings live there too.

### Features per rule

Each rule has its own measurable features, plus three every rule shares.

| Rule | Features |
|---|---|
| All | account age, amount size (log scale), severity |
| R1 low-trade cash-out | withdrawal as a share of deposits, trading turnover, seconds from deposit to withdrawal, withdrawal method differs from deposit method |
| R2 linked new accounts | accounts linked, what links them (device, address, instrument), share that took a signup bonus |
| R3 mirror trading | mirrored pairs, median gap between the two sides, stake ratio |
| R4 card testing | failed attempts, distinct instruments, window in seconds |
| R5 account takeover | new device, new country, credentials changed, seconds from login to withdrawal, destination never used before |

Rules that the AI later proposes (section 7) declare their own features when they are approved.

### The memory tool: `find_similar_cases`

A seventh read-only tool, beside the six the investigator has today.

1. **Filter.** Only past cases from the same rule.
2. **Score.** For each one, code compares its features with the current flag's: each feature
   gives a closeness between 0 and 1 (scaled difference for numbers, match or no match for
   yes/no features), and the closenesses are combined with weights.
3. **Rank.** Highest score first. On equal scores, cases a person decided come before cases only
   the AI decided, then newer before older.
4. **Return** the top 5, each as a short record: score, the key features, the AI's verdict, the
   reviewer's decision and reason. Plus counts over the 20 closest: how many were approved and
   how many rejected.

The weights, the number returned and the number counted are settings in the console.

**Always called.** The prompt tells the AI to call `find_similar_cases` right after reading the
flag. The loop enforces it in code: a `submit_case_file` that comes before any memory call is
answered with an error asking for the memory call first, and counts as the investigation's one
repair attempt.

**Untrusted text.** Reviewer reasons are text written by people. They reach the AI only inside
the tool result, never in the system prompt, as world text does today.

## 4. Fast-forward and the simulated reviewer

### The command

```
make fastforward DAYS=14                  # free: the no-model baseline investigates
make fastforward DAYS=14 AGENT=live       # the site's model; costs money, stops at MAX_USD
```

It runs a world on a simulated clock (as `make eval` does today): background traffic, the
easier scenarios (F1 to F5, D1 to D4) at the usual rate, the rules, the investigator (called
directly, not through the queue), and the simulated reviewer. Weeks of activity take minutes. At the end it writes the memory,
and any lessons it drafted, to `backend/app/learning/seed/memory.json`.

That file is committed, and the app loads it at startup when the memory is empty. This is how
the public site starts with a memory to show, even though Render cannot run the command and
every world reset wipes the world. Everything in it is synthetic.

### The simulated reviewer

It decides each case from the simulator's answer key: approve when the AI's recommendation
matches the truth, reject otherwise. It writes its reason from the case's evidence, for
example "Withdrawal went back to the card the deposit came from; ordinary customer", never by
naming a scenario code or the answer key. A setting makes it wrong a given share of the time
(default 0), to test how the system copes with a careless reviewer.

It reads the answer key, so it lives in `app.scoring`, the only package allowed to.
`tests/test_isolation.py` must keep `detection` and `agent` from reaching it, and the memory
must never carry the answer key itself, only the reviewer's decisions.

### Lessons in fast-forward

When the simulated reviewer rejects a case, the AI drafts a lesson as it would for a person
(section 6). In fast-forward the drafts are left waiting in the console for a person; the
simulated reviewer never approves lessons. Drafting needs a model, so a baseline run drafts no
lessons. A model run drafts at most `LESSON_DRAFTS` (default 20) and counts them toward
`MAX_USD`.

## 5. New and hard scenarios

### What is missing today

Every fraud scenario matches one rule and is graded high; every look-alike is graded low. The
model never disagreed with the rule that fired (README, Limitations). The new scenarios must
make the answer unclear, so that memory and playbooks have something to improve.

### Levels

| Level | Scenarios | What it tests |
|---|---|---|
| 1 | F1 to F5, D1 to D4 (today's) | Builds up precedents |
| 2 | Variants the rules misgrade: look-alikes graded high (a traveller who logs in abroad and withdraws to their usual card), fraud graded low (card testing with one card, slowly) | Whether precedents and lessons change the AI's verdict |
| 3 | Fraud no rule catches: chargeback after withdrawal, a hedging ring of three or more accounts with uneven stakes, multi-accounting on different devices that share a withdrawal destination | Whether rule proposals discover new patterns (section 7) |

The normal run starts at level 1 and moves up after `LEVEL_AFTER_SCENARIOS` scenarios
(default 20) at the current level. A new world starts at level 1 again. A visitor's injection
menu shows the scenarios of the current level and below.

Level 3 fraud raises no flag, so it is never investigated. It shows up only in the collected
data that rule proposals read, and in the scorecard as missed fraud.

### Written by a Claude Fable 5.2 subagent

The owner's choice: the new scenarios are written during development by a Claude Code subagent
running Claude Fable 5.2. The app itself never calls Anthropic.

- **Scripts like today's.** Each scenario is a script of timed steps built from the same
  actions as F1 to F5 (`simulator/scenarios/script.py`), so its events look exactly like
  ordinary ones, with no marker in the payload.
- **Checked by tests.** Each scenario states its answer: fraud or not, the typology, and what
  the rules are expected to do (for example "R5 fires, graded high" or "no rule fires"). A test
  plays it among background traffic and checks the rules do exactly that.
- **Free to run.** Writing them uses Claude Code, not the API; running them costs nothing.
- **Typologies.** Level 3 adds typologies the case file cannot name today (`hedging_ring`,
  `structuring`, `multi_accounting`). Level 3 fraud raises no flag, so the case file needs them
  only once a rule proposal catches it; adding them changes the schema and the prompt. As built
  (M12), only the answer key has them; the case file gains them in M14.
- **As built (M12).** Thirteen scenarios: H1 to H8 at level 2, one innocent graded high and one
  fraud graded low for each of R1, R2, R4 and R5 (R3 has no low or medium grade), and X1 to X5
  at level 3. Dropped: chargeback (needs an event type the simulator does not have) and slow
  card testing (does not fit in a 40 s scenario). The table is in `docs/architecture.md`.

## 6. Playbooks and lessons

### Playbooks

One playbook per rule (R1 to R5 today, and each approved new rule), plus one general playbook.
A playbook is a list of short lessons, for example: "R4: check whether all the failed attempts
used one card before calling it card testing."

When the AI investigates a flag, its prompt includes that rule's playbook and the general one.
Each playbook has a size limit (`PLAYBOOK_MAX_TOKENS`, default 600), so cost per case grows by a
bounded amount.

**An exception to a project rule.** Today no text from the world reaches the system prompt.
Lessons will. That is acceptable only because a person approves every lesson, and because code
rejects a draft that copies world text: display names, payload strings, IDs.

### How a lesson is made

1. A reviewer rejects a case file and must give a reason. (An approval may have one.)
2. The case, the AI's output and the reviewer's reason are kept in memory (section 3).
3. The AI drafts one short lesson for that rule's playbook, or the general one.
4. The draft waits in the console. A person approves, edits or rejects it.
5. A person can also write a lesson from scratch.

The person reviewing a draft sees everything the AI used to write it: the case, the events it
cited, the tool results it saw, its case file and the reviewer's reason.

Lesson drafts use a model, so they have a daily cap (`LESSON_DRAFTS_PER_DAY`, default 20) that
counts toward the daily budget.

### The library

In the console, a page that works like a file explorer: playbooks on the left, their lessons on
the right. A person can add, edit, delete, switch off and reorder lessons. Every change makes a
new version of the playbook, and any version can be restored. Each lesson shows where it came
from.

### Measuring

The scorecard gains one measure: how often reviewers agree with the AI, per playbook version.
A version that makes things worse is visible and can be rolled back.

## 7. Rules as data and AI rule proposals

### Rules as data

Today R1 to R5 are Python classes with thresholds in `DetectionConfig`. To let the AI propose
rules and a person edit them without a deploy:

- Thresholds and windows move to the database, editable in the console, versioned. R1 to R5
  keep their code and read their numbers from there.
- New rules are definitions in a small language: conditions over events in a time window,
  grouped by account or by shared device, address or instrument, with what makes a match low,
  medium or high. Code checks each definition before it is saved.
- Each rule has a version history and can be rolled back.

### When the AI proposes

The admin chooses one trigger in the console:

| Trigger | Counts |
|---|---|
| By time | every N days (default 30) |
| By total events | every N events, flagged or not |
| By reviewed cases | every N cases the AI has finished investigating |
| By completed cases | every N reviewed cases a person has also decided |

### What a proposal contains

The AI reads summaries of the collected data (computed by code, not raw events) and the cases
in memory, and proposes changes: a new rule, a changed threshold or window, or switching off a
rule. Each change comes with:

- the AI's reasoning;
- statistics from a **backtest**: code replays the change over the collected data and counts
  what it would have flagged, how many of those were fraud, and how many were false alarms;
- the counts split into cases a person confirmed and cases only the AI decided, so the reviewer
  can see how much of the evidence a person has checked.

A person approves, edits or rejects each change separately. An approved change can run first
in dry-run mode (it records what it would flag without raising flags) before it goes live.

**As built (M14).** The details are in `docs/architecture.md` ("Rules as data", "Rule
proposals"). Where it differs from the above:

- Only a new rule has a dry run. A threshold change or a switch-off takes effect when approved.
- R1 to R5's thresholds stay console settings; their version history records each change.
- "Fraud" in a backtest means a case on the same accounts was decided fraud, by a person or by
  the investigator alone; the app never reads the simulator's answers. Most of a new rule's
  matches were never investigated, and the console says so.
- The language catches X2 to X5 among background traffic with no false alarm. It cannot single
  out the hedging ring (X1): that needs "the same accounts, round after round".
- A "Run a round now" button was built (open question 1), so a round can be shown without
  waiting for the trigger. It uses a round of the day's allowance and a live investigation.
  Remove it if the owner prefers triggers only.

### Proposal library and merging

Every proposal is kept in a proposal library. When a round runs while earlier proposals are
still unreviewed, the AI reviews all of them with the new data and produces one final proposal.
Code reruns the backtest for it; the AI's own figures are never shown as statistics. A conflict
between proposals (one raises a threshold, another lowers it) is stated, with both originals.
The earlier proposals stay in the library, marked as merged into the final one.

## 8. The console

A new page of the same app, at `/console`, with no login.

| Section | Contents |
|---|---|
| Settings | Every setting in this document, and the ones that are environment variables today (budgets, concurrency, thresholds). Stored in the database, applied without a restart, each change logged with what it was before. |
| Playbooks | The library (section 6). |
| Lesson queue | Drafts waiting for a person, with the data behind each. |
| Proposals | The current final proposal, and the library of earlier ones. |
| Memory | Past cases, searchable, with verdicts and reasons. |
| Change log | Every change to settings, lessons and rules. |

Frontend: Zustand for state that lives only in the page, TanStack Query for data from the
server. The existing pages keep their current reducer for the live stream.

**Known risk.** With no login, anyone who can open the site can change settings, lessons and
rules. On the public demo that is anyone with the link. The owner accepted this for the
hackathon.

## 9. Data sources

For now, the simulator is the only source. Rule 1 is removed, so real data can be added later.

Ways in, for later: a signed webhook, API polling, file import (CSV or JSON), and a Deriv
connector. Each source would have its own key and a field mapping to our event format. A Deriv
connector can only read accounts whose holders grant access, such as the owner's own demo
account; it is not a source of many customers. Public test data that could be imported (PaySim,
SAML-D, IBM's AML generator, Plaid Sandbox, Stripe test mode) has no trades, so it fits only
part of this project.

## 10. Risks

| Risk | Mitigation |
|---|---|
| A wrong lesson affects every later case | A person approves each lesson; versions and rollback; agreement per version in the scorecard. |
| The AI learns its reviewers' habits | The simulated reviewer's error rate tests this; a person can review any case again. |
| Proposals rest partly on the AI's own verdicts | Statistics split into person-confirmed and AI-only counts. |
| Fraud the rules miss is never investigated, so never learned from | Level 3 scenarios, and the collected data that rule proposals read. |
| Text in the data tricks the AI | World text only in tool results; lesson drafts checked for copied world text; a person approves every lesson. |
| No login on the console | Accepted for the hackathon. |
| Case data goes to the model provider | Accepted for now. The paid Gemini API keeps prompts briefly for abuse checks; zero data retention needs Vertex AI, or approval from Anthropic or OpenAI. |
| Prompt size and cost grow | Playbook size limit; memory returns 5 short records. |

## 11. Costs

Each needs the owner's go-ahead before it runs (rule 7).

| What | Estimate |
|---|---|
| `make fastforward`, baseline | $0 |
| `make fastforward AGENT=live`, Gemini | about $0.07 a case; 14 days is about 1,300 cases, about $90 |
| Writing scenarios (Claude Code subagent) | no API cost |
| Lesson drafts | capped per day and per run |
| `make record` again | needed after this work (below); $0.43 last time, more with longer prompts |

**Recordings will break.** The memory tool changes the tool set, playbooks and new typologies
change the prompt, and the investigator must call a new tool. Every committed recording must
be recorded again with `make record` before the public site can replay investigations, and new
scenarios need recordings of their own.

## 12. Build order

| Milestone | Contents | Done when |
|---|---|---|
| M10 Memory | `learning.db`, memory records, features per rule, `find_similar_cases`, the always-call check | An investigation cannot finish without a memory call; tests cover scoring and ranking |
| M11 Fast-forward | `make fastforward`, the simulated reviewer, the seed file loaded at startup | A baseline run fills memory offline; the isolation test still passes |
| M12 Scenarios and levels | The new scenarios (written first, see section 5), levels in the director and the inject menu, new typologies | Each scenario behaves as its answer says among background traffic |
| M13 Playbooks and console | Playbooks in the prompt, lesson drafts, the console (settings, library, lesson queue, memory, change log) | A rejection produces a draft; an approved lesson appears in the next prompt |
| M14 Rule proposals | Rules as data, triggers, proposals, backtests, merging, dry-run | A level 3 pattern is proposed as a rule and its backtest catches it |
| M15 Recordings and write-up | `make record`, README and architecture notes | The public site replays the new flow, labelled honestly |

**As built (M15).** Recordings consult memory, but a frozen copy of the committed seed, and so
do their replays: a memory that grows could never replay exactly. Features measure an account's
age up to the flag's last event, not to when the flag was processed, for the same reason.
Levels 1 and 2 were recorded on 22 Dec 2026 for $1.55. All nine of level 1 were kept; of level
2 only H6 and H7, because Gemini agreed with the rules' wrong grading on the other six, twice
each. Level 3 raises no flag and has nothing to record.

## 13. Open questions

1. Should the console have a "Run now" button that starts a rule-proposal round immediately?
   (Built in M14, pending the owner's answer.)
2. Should the simulated reviewer's mistakes be random, or biased toward one kind of case?
3. On the public site, lessons and settings changed by visitors are lost when Render restarts
   the app. Is that acceptable, or should the console be read-only there?
