import { QueryClient } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { Console } from "./Console";
import { describeDefinition, g } from "./describe";
import { INITIAL, useConsole } from "./store";
import type {
  BacktestResult,
  Collected,
  Outcomes,
  Proposal,
  ProposedChange,
  RoundView,
  RuleDefinition,
  RuleSummary,
  RuleVersion,
} from "./types";

// Routes are keyed "METHOD url"; each answers afresh, so a test can change what the server holds.
type Route = (body: unknown) => Response;
let routes: Record<string, Route>;
let requests: { url: string; method: string; body?: unknown }[];

class QuietEventSource {
  readyState = 0;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  addEventListener() {}
  close() {}
}

beforeEach(() => {
  requests = [];
  routes = {};
  useConsole.setState(INITIAL);
  vi.stubGlobal("EventSource", QuietEventSource);
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      const request: (typeof requests)[number] = { url, method };
      if (typeof init?.body === "string") request.body = JSON.parse(init.body);
      requests.push(request);
      const route = routes[`${method} ${url}`];
      return Promise.resolve(route ? route(request.body) : new Response("missing", { status: 404 }));
    }),
  );
});

afterEach(() => {
  cleanup();
});

function renderConsole(tab: (typeof INITIAL)["tab"]) {
  useConsole.setState({ tab });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(<Console client={client} />);
}

const sent = (method: string, url: string) => requests.filter((r) => r.method === method && r.url === url);
const gets = (url: string) => sent("GET", url).length;

// --- fixtures ---

const AT = "2026-12-22T10:00:05.000000Z";
const PROPOSALS = "/api/console/proposals?limit=200";
const ROUND = "/api/console/proposals/round";

const STRUCTURING: RuleDefinition = {
  name: "Structured cash-out",
  description: "Several withdrawals soon after a deposit, adding up to nearly all of it, with no trading in between.",
  typology: "structuring",
  on: "withdrawal_requested",
  group_by: "account",
  window_s: 60,
  conditions: [
    { measure: { of: "count", event: "withdrawal_requested", where: [] }, op: ">=", value: 3 },
    { measure: { of: "count", event: "trade_opened", where: [] }, op: "<=", value: 0 },
    {
      measure: { of: "sum", event: "withdrawal_requested", field: "amount" },
      per: {
        of: "sum",
        event: "deposit_attempt",
        field: "amount",
        where: [{ field: "status", op: "==", value: "succeeded" }],
      },
      op: ">=",
      value: 0.7,
    },
  ],
  severity: "high",
};

// What backend/app/detection/language.py writes for STRUCTURING, copied from its output.
const STRUCTURING_WORDS =
  "On each withdrawal_requested event, looks at each account over the last 60 s. Matches when:\n" +
  "- withdrawal_requested events ≥ 3\n" +
  "- trade_opened events ≤ 0\n" +
  "- (total amount of withdrawal_requested) / (total amount of deposit_attempt where status = succeeded) ≥ 0.7\n" +
  "Graded high.";

function rule(overrides: Partial<RuleSummary> = {}): RuleSummary {
  return {
    rule_id: "R1",
    kind: "builtin",
    version: 0,
    name: "Low-trade cash-out",
    mode: "live",
    typology: "low_trade_cashout",
    definition: null,
    thresholds: { r1_window_s: 60, r1_max_trade_ratio: 0.1 },
    text: "r1_window_s = 60\nr1_max_trade_ratio = 0.1",
    created_at: null,
    note: "as built",
    proposal_id: null,
    dry_runs: 0,
    ...overrides,
  };
}

const N1 = rule({
  rule_id: "N1",
  kind: "data",
  version: 2,
  name: "Structured cash-out",
  mode: "dry_run",
  typology: "structuring",
  definition: STRUCTURING,
  thresholds: {},
  text: STRUCTURING_WORDS,
  created_at: AT,
  note: "",
  proposal_id: "prop_a",
  dry_runs: 7,
});

function rules(): RuleSummary[] {
  return [rule(), rule({ rule_id: "R3", name: "Mirror trading", mode: "off", typology: "mirror_trading", thresholds: {} }), N1];
}

function outcomes(overrides: Partial<Outcomes> = {}): Outcomes {
  return {
    groups: 0,
    accounts: 0,
    high: 0,
    medium: 0,
    low: 0,
    person_fraud: 0,
    person_not_fraud: 0,
    ai_fraud: 0,
    ai_not_fraud: 0,
    not_investigated: 0,
    also_flagged_by_others: 0,
    ...overrides,
  };
}

function backtest(overrides: Partial<BacktestResult> = {}): BacktestResult {
  return {
    kind: "new_rule",
    rule_id: "N9999",
    events: 4812,
    accounts_seen: 160,
    first_event_at: AT,
    last_event_at: "2026-12-22T11:00:05.000000Z",
    flagged: outcomes({ groups: 9, accounts: 9, high: 9, person_fraud: 4, person_not_fraud: 1, ai_fraud: 2, ai_not_fraud: 0, not_investigated: 2, also_flagged_by_others: 3 }),
    gained: outcomes({ groups: 9, accounts: 9, high: 9, person_fraud: 4, person_not_fraud: 1, ai_fraud: 2, not_investigated: 2 }),
    lost: outcomes(),
    examples_gained: [
      {
        severity: "high",
        account_ids: ["acc_000301"],
        at: AT,
        reason: "Structured cash-out. withdrawal_requested events: 3.",
        events: 6,
        known: "person_fraud",
      },
    ],
    examples_lost: [],
    took_s: 0.42,
    note: "Counted by code over the collected events. Fraud or not is known only where a case on the same accounts was decided, by a person or by the investigator alone; the rest was never investigated.",
    ...overrides,
  };
}

function proposedChange(overrides: Partial<ProposedChange> = {}): ProposedChange {
  return {
    change_id: "c1",
    kind: "new_rule",
    rule_id: null,
    definition: STRUCTURING,
    setting: null,
    value: null,
    current: null,
    reasoning: "Withdrawals split in threes after a deposit are not flagged by any rule.",
    backtest: backtest(),
    problem: null,
    status: "waiting",
    carries: [],
    decided_at: null,
    note: null,
    applied: null,
    edited: false,
    ...overrides,
  };
}

const THRESHOLD = proposedChange({
  change_id: "c2",
  kind: "threshold",
  rule_id: "R4",
  definition: null,
  setting: "r4_window_s",
  current: 60,
  value: 90,
  reasoning: "R4 fires late.",
  backtest: backtest({ kind: "threshold", rule_id: "R4" }),
});

function proposal(overrides: Partial<Proposal> = {}): Proposal {
  return {
    proposal_id: "prop_a",
    created_at: AT,
    cause: "manual",
    status: "waiting",
    summary: "One new rule and a wider window for R4.",
    changes: [proposedChange(), THRESHOLD],
    merged_from: [],
    merged_into: null,
    conflicts: [],
    model: "gemini-4-hydrogen",
    input_tokens: 21000,
    output_tokens: 900,
    steps: [
      { tool: "overview", arguments: {}, summary: "4812 events, 6 rules", error: false },
      { tool: "find_groups", arguments: { event: "withdrawal_requested", min_count: 3 }, summary: "9 groups", error: false },
      { tool: "test_rule", arguments: { definition: { name: "bad" } }, summary: "window_s: must be above 0", error: true },
    ],
    problem: null,
    data: { events: 4812, accounts: 160, cases: 22, from: AT, to: "2026-12-22T11:00:05.000000Z" },
    ...overrides,
  };
}

function round(overrides: Partial<RoundView> = {}): RoundView {
  return {
    running: false,
    problem: null,
    schedule: { trigger: "time", every: 30, since: AT, totals_since: {}, last_round_at: null },
    progress: 0.5,
    due_in: "in 29 days, 12:00:00",
    unit: "days",
    rounds_left_today: 3,
    ranges: {
      time: [0.01, 365, "days"],
      events: [1000, 100000000, "events"],
      investigated: [1, 1000000, "investigated cases"],
      reviewed: [1, 1000000, "reviewed cases"],
    },
    ...overrides,
  };
}

const COLLECTED: Collected = {
  events: 4812,
  accounts: 160,
  cases: 22,
  max_events: 200000,
  first_event_at: AT,
  last_event_at: "2026-12-22T11:00:05.000000Z",
  totals: { events: 9100, investigated: 30, reviewed: 12 },
};

function version(overrides: Partial<RuleVersion> = {}): RuleVersion {
  const { dry_runs: _, ...base } = N1;
  return { ...base, ...overrides };
}

function ruleRoutes() {
  routes["GET /api/console/rules"] = () => Response.json(rules());
  routes["GET /api/console/collected"] = () => Response.json(COLLECTED);
  routes["GET /api/console/rules/R1/versions"] = () => Response.json([version({ rule_id: "R1", kind: "builtin", version: 0, name: "Low-trade cash-out", mode: "live", thresholds: { r1_window_s: 60 } })]);
  routes["GET /api/console/rules/N1/versions"] = () =>
    Response.json([version(), version({ version: 1, mode: "live", note: "approved from prop_a" })]);
  routes["GET /api/console/rules/N1/dry-runs?limit=50"] = () =>
    Response.json({
      total: 7,
      dry_runs: [
        {
          rule_id: "N1",
          version: 2,
          recorded_at: AT,
          flag: {
            flag_id: "dry_1",
            rule_id: "N1",
            account_ids: ["acc_000301"],
            triggering_event_ids: ["evt_1"],
            severity: "high",
            reason: "Structured cash-out. withdrawal_requested events: 3.",
            created_at: AT,
          },
        },
      ],
    });
}

function proposalRoutes(list: Proposal[] = [proposal()]) {
  routes[`GET ${PROPOSALS}`] = () => Response.json(list);
  routes[`GET ${ROUND}`] = () => Response.json(round());
  routes["GET /api/console/rules"] = () => Response.json(rules());
}

// --- the rule language in words ---

test("a definition in words matches the backend's wording", () => {
  expect(describeDefinition(STRUCTURING)).toBe(STRUCTURING_WORDS);
  const high: RuleDefinition = {
    ...STRUCTURING,
    group_by: "instrument",
    severity: "medium",
    conditions: [
      {
        measure: { of: "distinct", event: "withdrawal_requested", field: "account", where: [{ field: "new_destination", op: "==", value: true }] },
        op: ">=",
        value: 3,
      },
    ],
    high_if: [{ measure: { of: "count", event: "credentials_changed", where: [{ field: "changed", op: "in", value: ["password", "email"] }] }, op: ">=", value: 1 }],
  };
  expect(describeDefinition(high)).toBe(
    "On each withdrawal_requested event, looks at the accounts using one payment instrument over the last 60 s. Matches when:\n" +
      "- distinct account in withdrawal_requested where new_destination = yes ≥ 3\n" +
      "Graded medium; high when also:\n" +
      "- credentials_changed events where changed in [password, email] ≥ 1",
  );
  expect([g(1234567), g(0.00001234), g(0.7), g(12.5), g(60)]).toEqual(["1.23457e+06", "1.234e-05", "0.7", "12.5", "60"]);
});

// --- rules ---

test("the rules list shows every rule with its mode, and a mode switch posts", async () => {
  ruleRoutes();
  routes["POST /api/console/rules/N1/mode"] = () => Response.json(version({ version: 3, mode: "live" }));
  renderConsole("rules");
  const list = await screen.findByRole("navigation", { name: "Rules" });
  const rows = within(list).getAllByRole("button");
  expect(rows.map((row) => row.textContent)).toEqual([
    expect.stringMatching(/R1.*Low-trade cash-out.*Built in.*Live/),
    expect.stringMatching(/R3.*Mirror trading.*Off/),
    expect.stringMatching(/N1.*Structured cash-out.*Approved from an AI proposal.*v2.*Dry run/),
  ]);

  // A built-in rule is live or off, never in dry run.
  const r1Modes = screen.getByRole("group", { name: "Mode of R1" });
  expect(within(r1Modes).getAllByRole("button").map((b) => b.textContent)).toEqual(["Live", "Off"]);
  expect(screen.getByText(/r1_window_s = 60/)).toBeTruthy();

  fireEvent.click(rows[2]!);
  const detail = await screen.findByRole("region", { name: "N1 Structured cash-out" });
  expect(detail.textContent).toContain(STRUCTURING_WORDS.split("\n")[0]);
  expect(detail.textContent).toContain("7 dry-run matches");
  const modes = within(detail).getByRole("group", { name: "Mode of N1" });
  expect(within(modes).getByRole("button", { name: "Dry run" }).getAttribute("aria-pressed")).toBe("true");
  fireEvent.click(within(modes).getByRole("button", { name: "Live" }));
  await waitFor(() => expect(sent("POST", "/api/console/rules/N1/mode")[0]?.body).toEqual({ mode: "live" }));
  await waitFor(() => expect(gets("/api/console/rules")).toBeGreaterThanOrEqual(2));
});

test("a refused mode switch shows the server's detail", async () => {
  ruleRoutes();
  routes["POST /api/console/rules/R1/mode"] = () => Response.json({ detail: "a built-in rule cannot run in dry run" }, { status: 422 });
  renderConsole("rules");
  const modes = await screen.findByRole("group", { name: "Mode of R1" });
  fireEvent.click(within(modes).getByRole("button", { name: "Off" }));
  expect((await screen.findByRole("alert")).textContent).toBe("a built-in rule cannot run in dry run");
});

test("a data rule shows its dry-run hits as raising no flag, its versions and where it came from", async () => {
  ruleRoutes();
  routes["POST /api/console/rules/N1/restore"] = () => Response.json(version({ version: 3, mode: "live" }));
  useConsole.setState({ rule: "N1" });
  renderConsole("rules");
  const hits = await screen.findByRole("region", { name: "What it would have flagged in dry run" });
  expect(hits.textContent).toContain("These raised no flag");
  expect(await within(hits).findByText("Structured cash-out. withdrawal_requested events: 3.")).toBeTruthy();
  expect(hits.textContent).toContain("7 matches recorded; the newest 1 shown");
  expect(hits.textContent).toContain("acc_000301");

  const restore = await screen.findByRole("button", { name: "Restore N1 version 1" });
  expect((screen.getByRole("button", { name: "Restore N1 version 2" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(restore);
  await waitFor(() => expect(sent("POST", "/api/console/rules/N1/restore")[0]?.body).toEqual({ version: 1 }));

  // The collected data, in the list's panel.
  const collected = screen.getByRole("region", { name: "Collected data" });
  expect(collected.textContent).toContain("4,812 of at most 200,000");
  expect(collected.textContent).toContain("events 9,100, investigated 30, reviewed 12");

  routes[`GET ${PROPOSALS}`] = () => Response.json([proposal()]);
  routes[`GET ${ROUND}`] = () => Response.json(round());
  fireEvent.click(screen.getByRole("button", { name: "prop_a" }));
  expect(screen.getByRole("tab", { name: "Proposals" }).getAttribute("aria-selected")).toBe("true");
  expect(await screen.findByRole("article", { name: "Proposal prop_a" })).toBeTruthy();
});

test("a data rule's definition can be edited, backtested and saved; a refusal shows every problem", async () => {
  ruleRoutes();
  routes["POST /api/console/backtest"] = () => Response.json(backtest({ kind: "edit_rule", rule_id: "N1" }));
  let refuse = true;
  routes["PUT /api/console/rules/N1"] = () =>
    refuse
      ? Response.json({ detail: "window_s: from 1 to 3600; conditions: at most 6" }, { status: 422 })
      : Response.json(version({ version: 3 }));
  useConsole.setState({ rule: "N1" });
  renderConsole("rules");
  fireEvent.click(await screen.findByRole("button", { name: "Edit the definition" }));
  const editor = screen.getByLabelText("Definition of N1");
  fireEvent.change(editor, { target: { value: "{ not json" } });
  expect(screen.getByText(/^Not valid JSON/)).toBeTruthy();
  expect((screen.getByRole("button", { name: "Save as a new version" }) as HTMLButtonElement).disabled).toBe(true);

  const edited = { ...STRUCTURING, window_s: 30 };
  fireEvent.change(editor, { target: { value: JSON.stringify(edited) } });
  expect(screen.getByText(/over the last 30 s/)).toBeTruthy(); // the edit in words
  fireEvent.click(screen.getByRole("button", { name: "Backtest" }));
  expect(await screen.findByRole("region", { name: "Backtest of your edit" })).toBeTruthy();
  expect(sent("POST", "/api/console/backtest")[0]?.body).toEqual({ kind: "edit_rule", rule_id: "N1", definition: edited });

  fireEvent.click(screen.getByRole("button", { name: "Save as a new version" }));
  expect((await screen.findByRole("alert")).textContent).toBe("window_s: from 1 to 3600; conditions: at most 6");
  refuse = false;
  fireEvent.click(screen.getByRole("button", { name: "Save as a new version" }));
  await waitFor(() => expect(screen.queryByLabelText("Definition of N1")).toBeNull());
  expect(sent("PUT", "/api/console/rules/N1")[1]?.body).toEqual({ definition: edited });
});

// --- proposals ---

test("a waiting proposal is shown first, with the AI's reasoning labelled and the backtest split by who decided", async () => {
  proposalRoutes([
    proposal({ proposal_id: "prop_old", status: "decided", created_at: "2026-12-21T10:00:00Z", changes: [] }),
    proposal(),
  ]);
  renderConsole("proposals");
  const waiting = await screen.findByRole("region", { name: "Waiting for a decision" });
  const shown = within(waiting).getByRole("article", { name: "Proposal prop_a" });
  const [newRule] = within(shown).getAllByRole("listitem").filter((item) => item.classList.contains("proposed-change"));
  const text = newRule!.textContent ?? "";
  expect(text).toContain('New rule "Structured cash-out"');
  expect(text).toContain("The AI's reasoning");
  expect(text).toContain("Written by the AI. It is not a statistic");
  expect(text).toContain("Withdrawals split in threes after a deposit");
  expect(text).toContain(STRUCTURING_WORDS.split("\n")[1]); // the definition in words
  expect(text).toContain("Counted by code");
  expect(text).toContain(backtest().note); // the note, verbatim
  expect(text).toContain("A person decided: fraud"); // an example's known outcome

  const table = within(newRule!).getByRole("table");
  const headers = within(table).getAllByRole("columnheader").map((h) => h.textContent);
  expect(headers).toEqual(
    expect.arrayContaining(["A person decided", "The investigator alone", "Never investigated", "Also flagged by other rules"]),
  );
  const flagged = within(table).getByRole("row", { name: /Flagged after the change/ });
  expect(within(flagged).getAllByRole("cell").map((c) => c.textContent)).toEqual(["9", "9", "9/0/0", "4", "1", "2", "0", "2", "3"]);

  // The threshold change says what moves, from what to what.
  expect(shown.textContent).toContain("R4 Card testing · r4_window_s: 60 → 90");
  // What the AI looked at.
  expect(shown.textContent).toContain("What the AI looked at (3 steps)");
  expect(shown.textContent).toContain('{"event":"withdrawal_requested","min_count":3}');
  expect(shown.textContent).toContain("Refused: window_s: must be above 0");
  expect(shown.textContent).toContain("Model gemini-4-hydrogen · 21000 in, 900 out tokens");
  expect(shown.textContent).toContain("4,812 collected events, 160 accounts and 22 cases");

  // The library holds both.
  const library = screen.getByRole("region", { name: "Proposal library" });
  expect(within(library).getAllByRole("button").map((b) => b.textContent)).toEqual([
    expect.stringContaining("prop_a"),
    expect.stringContaining("prop_old"),
  ]);
});

test("approving a new rule posts the chosen mode and the note, and refreshes proposals and rules", async () => {
  proposalRoutes();
  routes["POST /api/console/proposals/prop_a/changes/c1/approve"] = () =>
    Response.json({ proposal: proposal(), change: proposedChange({ status: "approved", rule_id: "N1" }) });
  renderConsole("proposals");
  const decide = await screen.findByRole("region", { name: "Decide on change c1" });
  expect((within(decide).getByRole("radio", { name: /In dry run/ }) as HTMLInputElement).checked).toBe(true);
  expect(within(decide).getByRole("button", { name: "Approve: start in dry run" })).toBeTruthy();
  fireEvent.click(within(decide).getByRole("radio", { name: /Live/ }));
  fireEvent.change(within(decide).getByLabelText("Note (optional)"), { target: { value: "Try it." } });
  fireEvent.click(within(decide).getByRole("button", { name: "Approve: start live" }));
  await waitFor(() =>
    expect(sent("POST", "/api/console/proposals/prop_a/changes/c1/approve")[0]?.body).toEqual({ mode: "live", note: "Try it." }),
  );
  await waitFor(() => expect(gets(PROPOSALS)).toBeGreaterThanOrEqual(2));
  await waitFor(() => expect(gets("/api/console/rules")).toBeGreaterThanOrEqual(2));
});

test("an edited change is backtested as edited and approved with the edit", async () => {
  proposalRoutes();
  routes["POST /api/console/backtest"] = () => Response.json(backtest({ kind: "threshold", rule_id: "R4" }));
  routes["POST /api/console/proposals/prop_a/changes/c2/approve"] = () =>
    Response.json({ proposal: proposal(), change: { ...THRESHOLD, status: "approved" } });
  renderConsole("proposals");
  const decide = await screen.findByRole("region", { name: "Decide on change c2" });
  fireEvent.click(within(decide).getByRole("button", { name: "Edit before approving" }));
  fireEvent.change(within(decide).getByLabelText("New value for r4_window_s"), { target: { value: "75" } });
  fireEvent.click(within(decide).getByRole("button", { name: "Backtest my edit" }));
  expect(await within(decide).findByRole("region", { name: "Backtest of your edit" })).toBeTruthy();
  expect(sent("POST", "/api/console/backtest")[0]?.body).toEqual({ kind: "threshold", rule_id: "R4", setting: "r4_window_s", value: 75 });
  fireEvent.click(within(decide).getByRole("button", { name: "Approve edited change" }));
  await waitFor(() => expect(sent("POST", "/api/console/proposals/prop_a/changes/c2/approve")[0]?.body).toEqual({ value: 75 }));
});

test("a refused approval shows the server's detail", async () => {
  proposalRoutes();
  routes["POST /api/console/proposals/prop_a/changes/c1/approve"] = () =>
    Response.json({ detail: "change c1 is already decided" }, { status: 409 });
  renderConsole("proposals");
  const decide = await screen.findByRole("region", { name: "Decide on change c1" });
  fireEvent.click(within(decide).getByRole("button", { name: "Approve: start in dry run" }));
  expect((await within(decide).findByRole("alert")).textContent).toBe("change c1 is already decided");
});

test("rejecting a change posts the note", async () => {
  proposalRoutes();
  routes["POST /api/console/proposals/prop_a/changes/c2/reject"] = () =>
    Response.json({ proposal: proposal(), change: { ...THRESHOLD, status: "rejected" } });
  renderConsole("proposals");
  const decide = await screen.findByRole("region", { name: "Decide on change c2" });
  fireEvent.change(within(decide).getByLabelText("Note (optional)"), { target: { value: "Not now." } });
  fireEvent.click(within(decide).getByRole("button", { name: "Reject change" }));
  await waitFor(() =>
    expect(sent("POST", "/api/console/proposals/prop_a/changes/c2/reject")[0]?.body).toEqual({ note: "Not now." }),
  );
});

test("a change refused by code cannot be approved, and a decided one says what approving did", async () => {
  proposalRoutes([
    proposal({
      changes: [
        proposedChange({ problem: "definition: on login, new_destination is not a field" }),
        proposedChange({
          change_id: "c2",
          status: "approved",
          rule_id: "N1",
          decided_at: AT,
          applied: "added N1, in dry run",
          note: "Try it.",
          edited: true,
        }),
      ],
    }),
  ]);
  renderConsole("proposals");
  const shown = await screen.findByRole("article", { name: "Proposal prop_a" });
  expect(shown.textContent).toContain("Refused by code's checks: definition: on login, new_destination is not a field");
  expect(shown.textContent).toContain("This change cannot be approved as it stands.");
  expect(within(shown).queryByRole("region", { name: "Decide on change c1" })).toBeNull();
  expect(within(shown).queryByRole("button", { name: /^Approve/ })).toBeNull();
  expect(shown.textContent).toContain("What approving did: added N1, in dry run.");
  expect(shown.textContent).toContain('New rule "Structured cash-out", added as N1');
  expect(shown.textContent).toContain("Edited by a person");
});

test("run now posts, says what a round costs, polls while it runs and reads the proposals when it ends", async () => {
  proposalRoutes([]);
  let running = false;
  routes[`GET ${ROUND}`] = () => Response.json(round({ running }));
  routes["POST /api/console/proposals/run"] = () => {
    running = true;
    return Response.json(round({ running: true }), { status: 202 });
  };
  renderConsole("proposals");
  const panel = await screen.findByRole("region", { name: "Rounds of proposals" });
  expect(panel.textContent).toContain("on a paid key it costs money");
  expect(panel.textContent).toContain("counts toward the rounds left today");
  expect(panel.textContent).toContain("in 29 days, 12:00:00");
  fireEvent.click(within(panel).getByRole("button", { name: "Run a round now" }));
  await waitFor(() => expect(sent("POST", "/api/console/proposals/run")).toHaveLength(1));
  expect(await within(panel).findByRole("button", { name: "Round running…" })).toBeTruthy();

  const before = gets(PROPOSALS);
  routes[`GET ${PROPOSALS}`] = () =>
    Response.json([proposal({ status: "failed", changes: [], summary: null, problem: "no proposal: no model key is configured" })]);
  running = false;
  routes[`GET ${ROUND}`] = () => Response.json(round({ problem: "no proposal: no model key is configured" }));
  await waitFor(() => expect(within(panel).getByRole("button", { name: "Run a round now" })).toBeTruthy(), { timeout: 4000 });
  await waitFor(() => expect(gets(PROPOSALS)).toBeGreaterThan(before));
  expect(panel.textContent).toContain("The last round's problem: no proposal: no model key is configured");
  const library = screen.getByRole("region", { name: "Proposal library" });
  expect(await within(library).findByText(/no model key is configured/)).toBeTruthy();
});

test("run now shows the server's 409 when a round is already running", async () => {
  proposalRoutes([]);
  routes["POST /api/console/proposals/run"] = () =>
    Response.json({ detail: "a round of rule proposals is already running" }, { status: 409 });
  renderConsole("proposals");
  const panel = await screen.findByRole("region", { name: "Rounds of proposals" });
  fireEvent.click(within(panel).getByRole("button", { name: "Run a round now" }));
  expect((await within(panel).findByRole("alert")).textContent).toBe("a round of rule proposals is already running");
});

test("the schedule can be changed within its range, and a refusal shows the detail", async () => {
  proposalRoutes([]);
  routes["PUT /api/console/proposals/schedule"] = (body) => {
    const { every } = body as { every: number };
    if (every < 1000) return Response.json({ detail: "every: from 1000 to 1e+08 events" }, { status: 422 });
    return Response.json(round({ schedule: { ...round().schedule, trigger: "events", every }, unit: "events" }));
  };
  renderConsole("proposals");
  const panel = await screen.findByRole("region", { name: "Rounds of proposals" });
  fireEvent.change(within(panel).getByLabelText("Trigger"), { target: { value: "events" } });
  const every = within(panel).getByLabelText("Every (events)");
  expect(every.getAttribute("min")).toBe("1000");
  fireEvent.change(every, { target: { value: "5" } });
  fireEvent.click(within(panel).getByRole("button", { name: "Save schedule" }));
  expect((await within(panel).findByRole("alert")).textContent).toBe("every: from 1000 to 1e+08 events");
  fireEvent.change(every, { target: { value: "5000" } });
  fireEvent.click(within(panel).getByRole("button", { name: "Save schedule" }));
  await waitFor(() => expect(panel.textContent).toContain("By total events, every 5000 events"));
  expect(sent("PUT", "/api/console/proposals/schedule")[1]?.body).toEqual({ trigger: "events", every: 5000 });
});

test("a merged proposal says what it was merged into; the final one lists where it came from and its conflicts", async () => {
  const earlier = proposal({
    proposal_id: "prop_old",
    status: "merged",
    merged_into: "prop_new",
    created_at: "2026-12-21T10:00:00Z",
    changes: [{ ...THRESHOLD, change_id: "c1", status: "merged" }],
  });
  const final = proposal({
    proposal_id: "prop_new",
    merged_from: ["prop_old"],
    changes: [{ ...THRESHOLD, change_id: "c1", value: 45, carries: ["prop_old/c1"] }],
    conflicts: [
      {
        target: "r4_window_s",
        description: "prop_old/c1 sets r4_window_s to 90; prop_new/c1 sets it to 45",
        changes: ["prop_old/c1", "prop_new/c1"],
      },
    ],
  });
  proposalRoutes([final, earlier]);
  renderConsole("proposals");
  const shown = await screen.findByRole("article", { name: "Proposal prop_new" });
  expect(shown.textContent).toContain("Merged from prop_old");
  const conflicts = within(shown).getByRole("region", { name: "Conflicts" });
  expect(conflicts.textContent).toContain("prop_old/c1 sets r4_window_s to 90; prop_new/c1 sets it to 45");
  expect(conflicts.textContent).toContain("originals: prop_old/c1, prop_new/c1");
  expect(shown.textContent).toContain("Carries on: prop_old/c1");

  // Open the earlier one from the final proposal.
  fireEvent.click(within(shown).getByRole("button", { name: "prop_old" }));
  const opened = await screen.findByRole("article", { name: "Proposal prop_old" });
  expect(opened.textContent).toContain("Merged into prop_new");
  expect(within(opened).queryByRole("region", { name: /Decide on change/ })).toBeNull();
  expect(opened.textContent).toContain("Merged into a later proposal: decide there.");
});

test("a failed proposal shows its problem", async () => {
  proposalRoutes([proposal({ status: "failed", changes: [], summary: null, steps: [], problem: "the model failed: timed out" })]);
  renderConsole("proposals");
  const library = await screen.findByRole("region", { name: "Proposal library" });
  fireEvent.click(within(library).getByRole("button", { name: /prop_a/ }));
  const opened = await screen.findByRole("article", { name: "Proposal prop_a" });
  expect(opened.textContent).toContain("the model failed: timed out");
  expect(screen.getByRole("region", { name: "Waiting for a decision" }).textContent).toContain("No proposal is waiting");
});
