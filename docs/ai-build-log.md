# AI build log

Which AI tools built Casefile, what each one did, and what the owner did. Every claim here can
be checked against the commit history: all 62 commits made before this log was added (8 to
22 Dec 2026) carry a `Co-Authored-By` line naming the model that wrote them. Claude's later
commits do too, and add Claude Opus 5.6 from 23 Dec 2026.

## Tools and what each did

| Tool | What it did |
|---|---|
| **Claude Code** (Anthropic's coding agent), running Claude Opus 5.5 (47 commits) and Claude Fable 5.2 (15 commits) | Wrote the code, the tests and the documentation, milestone by milestone, from the owner's brief ([PROJECT_BRIEF.md](../PROJECT_BRIEF.md)). Also ran the test suite, the evaluation and the recordings, and reported after each milestone what was built, how it was checked and what was missing. |
| **Claude Code subagent** (Claude Fable 5.2) | Wrote the thirteen harder scenarios of levels 2 and 3 as scripts of timed steps, each with a stated answer that a test checks against the rules. |
| **Claude in Chrome** (browser extension, driven by Claude Code) | Read the Render deploy logs, checked the live page after each deploy, and created the keep-awake AWS Lambda, after the owner signed in to each service. |
| **Firecrawl** (web page reader, called by Claude Code) | Read public documentation during the build, such as Deriv's market data API and this hackathon's rules. |
| **Google Gemini** (`gemini-4-hydrogen`) | The model inside the product. During the build it also produced the measured results: the 150-request evaluation in the README (12 Dec 2026, about $3.60) and the recorded investigations that replay mode plays back (12 Dec, $0.43; again with memory on 22 Dec, $1.55). |

## What the owner did

- Set the scope and the rules in the brief.
- Made the product decisions, each dated in [CLAUDE.md](../CLAUDE.md): Gemini as the model,
  the move to its paid tier, which flags are investigated automatically, replay mode, the daily
  budget, hosting, visitors' own keys and their providers, and the learning features in
  [design.md](design.md).
- Approved every action that spends money or leaves the machine: model runs, pushes and
  deploys. The assistant is not allowed to do these without asking (rule 7 in `CLAUDE.md`).
- Signed in to Render and AWS, and supplied the model's API key.

## How the AI's work was checked

- **Tests first.** A failing test was written before the code for rules, the validator and
  scenarios. `make test` runs 992 backend tests and 99 frontend tests, with no network and no
  API key; a guard fails any test that opens a real connection.
- **The model in the product is not trusted either.** Plain code checks every event a case file
  cites. Tests keep the investigator from importing the simulator's answers, and plant a prompt
  injection in a customer's display name.
- **Results are measured, not claimed.** The scorecard compares the rules and the agent with
  the simulator's ground truth; the README reports the misses along with the hits.
- **Honest labels.** A replayed investigation is shown as "Recorded run", and the README says
  which model providers have never been run with a real key.

## AI inside the product

AI does the main job: for each flag, the model investigates with read-only tools and writes the
case file. It also drafts a lesson when a person rejects a case file, and proposes new or
changed detection rules from the collected data. A person approves each of these before it
takes effect. The README's [How it works](../README.md#how-it-works) section has the detail.
