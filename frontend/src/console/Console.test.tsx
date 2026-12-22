import { QueryClient } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { DISCLAIMER } from "../constants";
import { Root } from "../Root";
import { Console } from "./Console";
import { memoryQuery } from "./queries";
import { INITIAL, useConsole } from "./store";
import type { Change, Draft, Lesson, MemoryPage, MemoryRecord, Playbook, SettingView, VersionInfo } from "./types";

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

function renderConsole(tab: (typeof INITIAL)["tab"] = "lessons") {
  useConsole.setState({ tab });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(<Console client={client} />);
}

const sent = (method: string, url: string) => requests.filter((r) => r.method === method && r.url === url);
const gets = (url: string) => sent("GET", url).length;

// --- fixtures ---

const AT = "2026-12-22T10:00:05.000000Z";

function draft(overrides: Partial<Draft> = {}): Draft {
  return {
    draft_id: "drf_1",
    case_id: "case_0001",
    rule_id: "R4",
    playbook: "R4",
    text: "Check whether the failed attempts used one card before calling it card testing.",
    status: "waiting",
    problem: null,
    model: "gemini-4-hydrogen",
    input_tokens: 1200,
    output_tokens: 80,
    created_at: AT,
    decided_at: null,
    lesson_id: null,
    note: null,
    world: ["Ada Lovelace"],
    case: {
      flag: {
        flag_id: "flg_0001",
        rule_id: "R4",
        severity: "high",
        reason: "Nine failed card deposits in four minutes, then one that went through.",
        account_ids: ["acc_000201"],
      },
      accounts: [{ account_id: "acc_000201", display_name: "Ada Lovelace" }],
      case_file: {
        account_ids: ["acc_000201"],
        summary: "Many cards tried in a row.",
        timeline: [{ time: AT, description: "First failed deposit", event_ids: ["evt_a"] }],
        findings: [{ claim: "Nine different cards failed.", evidence_event_ids: ["evt_a", "evt_b"] }],
        typology: "card_testing",
        innocent_explanation: "A customer with an expired card.",
        confidence: 0.8,
        recommended_action: "restrict_account",
      },
      model: "gemini-4-hydrogen",
      playbooks: { R4: 2, general: 1 },
      steps: [
        {
          kind: "tool",
          name: "get_account_events",
          arguments: { account_id: "acc_000201" },
          summary: "12 events",
          duration_ms: 4,
          input_tokens: null,
          output_tokens: null,
          error: null,
        },
      ],
      cited_events: [
        {
          event_id: "evt_a",
          type: "deposit_attempt",
          account_id: "acc_000201",
          occurred_at: AT,
          payload: { amount: 10, method: "card", status: "failed" },
        },
      ],
      review: { decision: "reject", reason: "All the attempts used the same card.", reviewed_at: AT },
    },
    ...overrides,
  };
}

function lesson(id: string, text: string, overrides: Partial<Lesson> = {}): Lesson {
  return {
    lesson_id: id,
    text,
    enabled: true,
    source: "person",
    draft_id: null,
    case_id: null,
    created_at: AT,
    updated_at: AT,
    ...overrides,
  };
}

function playbook(name: string, overrides: Partial<Playbook> = {}): Playbook {
  return {
    name,
    title: name === "general" ? "General" : `${name} playbook`,
    version: 0,
    lessons: [],
    created_at: null,
    note: "",
    max_tokens: 600,
    tokens: 0,
    ...overrides,
  };
}

const R1_LESSONS = [
  lesson("les_1", "Look at how long the account has existed."),
  lesson("les_2", "A refund to the same card is not a cash-out.", {
    source: "draft",
    draft_id: "drf_9",
    case_id: "case_0042",
  }),
  lesson("les_3", "Compare the withdrawal with the deposits."),
];

function playbooks(): Playbook[] {
  return [
    playbook("R1", { version: 3, lessons: R1_LESSONS, tokens: 40, created_at: AT, note: "added a lesson" }),
    ...["R2", "R3", "R4", "R5", "general"].map((name) => playbook(name)),
  ];
}

const VERSIONS: VersionInfo[] = [
  { version: 3, created_at: AT, note: "added a lesson", lessons: 3, enabled: 3 },
  { version: 2, created_at: AT, note: "added a lesson", lessons: 2, enabled: 2 },
  { version: 1, created_at: AT, note: "added a lesson", lessons: 1, enabled: 1 },
];

function setting(overrides: Partial<SettingView> = {}): SettingView {
  return {
    name: "daily_investigation_budget",
    label: "Live investigations a day",
    description: "On the site's own model key.",
    group: "Investigations",
    kind: "int",
    minimum: 0,
    maximum: 10000,
    value: 50,
    default: 50,
    overridden: false,
    ...overrides,
  };
}

function memoryRecord(overrides: Partial<MemoryRecord> = {}): MemoryRecord {
  return {
    case_id: "case_0007",
    rule_id: "R4",
    severity: "high",
    flag_reason: "Nine failed card deposits.",
    features: { failed_deposits: 9, distinct_instruments: 9 },
    typology: "card_testing",
    recommended_action: "restrict_account",
    confidence: 0.9,
    model: null,
    playbooks: {},
    investigated_at: AT,
    decision: "approve",
    reason: "Clear pattern.",
    reviewer: "simulated",
    reviewed_at: AT,
    ...overrides,
  };
}

function change(overrides: Partial<Change> = {}): Change {
  return {
    change_id: 1,
    at: AT,
    area: "setting",
    target: "daily_investigation_budget",
    summary: "set Live investigations a day to 30",
    before: 50,
    after: 30,
    ...overrides,
  };
}

// --- routing and the page around the sections ---

test("/console renders the console, with the no-login notice and the disclaimer", () => {
  routes["GET /api/console/drafts"] = () => Response.json([]);
  render(<Root pathname="/console" />);
  expect(screen.getByRole("heading", { level: 1, name: "Casefile console" })).toBeTruthy();
  expect(screen.getByRole("note").textContent).toContain("There is no login");
  expect(screen.getByRole("note").textContent).toContain("change log");
  expect(screen.getByRole("link", { name: "Back to the live view" }).getAttribute("href")).toBe("/");
  expect(screen.getByTestId("disclaimer").textContent).toBe(DISCLAIMER);
  expect(screen.getByRole("contentinfo").contains(screen.getByTestId("disclaimer"))).toBe(true);
});

test("/ renders the live view, which links to the console", () => {
  render(<Root pathname="/" />);
  expect(screen.queryByText("Casefile console")).toBeNull();
  expect(screen.getByRole("heading", { level: 1, name: "Casefile" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "Console" }).getAttribute("href")).toBe("/console");
});

test("tabs switch sections, by click and by arrow keys", async () => {
  routes["GET /api/console/drafts"] = () => Response.json([]);
  routes["GET /api/console/playbooks"] = () => Response.json(playbooks());
  routes["GET /api/console/settings"] = () => Response.json([setting()]);
  renderConsole();
  const lessons = screen.getByRole("tab", { name: "Lesson queue" });
  expect(lessons.getAttribute("aria-selected")).toBe("true");
  fireEvent.keyDown(lessons, { key: "ArrowRight" });
  const playbooksTab = screen.getByRole("tab", { name: "Playbooks" });
  expect(playbooksTab.getAttribute("aria-selected")).toBe("true");
  expect(document.activeElement).toBe(playbooksTab);
  expect(await screen.findByRole("heading", { name: "R1 playbook" })).toBeTruthy();
  fireEvent.click(screen.getByRole("tab", { name: "Settings" }));
  expect(await screen.findByLabelText("Live investigations a day")).toBeTruthy();
  expect(screen.getByRole("tabpanel").getAttribute("aria-labelledby")).toBe("tab-settings");
});

// --- lesson queue ---

test("the queue lists drafts needing a person first and shows everything the AI used", async () => {
  routes["GET /api/console/drafts"] = () =>
    Response.json([
      draft({ draft_id: "drf_old", case_id: "case_0002", status: "approved", decided_at: AT, lesson_id: "les_x" }),
      draft({ draft_id: "drf_write", case_id: "case_0003", text: null, status: "needs_writing", problem: "no AI draft: no model is available" }),
      draft(),
    ]);
  renderConsole();
  const list = await screen.findByRole("region", { name: "Lesson drafts" });
  const rows = within(list).getAllByRole("button");
  expect(rows.map((row) => row.textContent)).toEqual([
    expect.stringContaining("Waiting for a person"),
    expect.stringContaining("Needs writing"),
    expect.stringContaining("Approved"),
  ]);
  expect(rows[1]?.textContent).toContain("no AI draft: no model is available");

  fireEvent.click(rows[0]!);
  const detail = screen.getByRole("region", { name: "Lesson draft for case case_0001" });
  const text = detail.textContent ?? "";
  expect(text).toContain("Nine failed card deposits in four minutes"); // the flag's reason
  expect(text).toContain("Ada Lovelace"); // accounts
  expect(text).toContain("Many cards tried in a row."); // case file summary
  expect(text).toContain("Nine different cards failed.");
  expect(text).toContain("evt_a, evt_b"); // findings with their event IDs
  expect(text).toContain("Card testing");
  expect(text).toContain("80%");
  expect(text).toContain("Restrict account");
  expect(text).toContain("get_account_events"); // steps
  expect(text).toContain('"status": "failed"'); // cited events, with their payloads
  expect(text).toContain("All the attempts used the same card."); // the reviewer's reason
  expect(text).toContain("by gemini-4-hydrogen · 1200 in, 80 out tokens");
});

test("approving a draft as drafted sends no edits and refreshes the queue", async () => {
  let stored = draft();
  routes["GET /api/console/drafts"] = () => Response.json([stored]);
  routes["POST /api/console/drafts/drf_1/approve"] = () => {
    stored = draft({ status: "approved", decided_at: AT, lesson_id: "les_new" });
    return Response.json({ draft: stored, lesson: lesson("les_new", stored.text ?? "") });
  };
  renderConsole();
  fireEvent.click(await screen.findByRole("button", { name: /Waiting for a person/ }));
  fireEvent.click(screen.getByRole("button", { name: "Approve as drafted" }));
  await screen.findByText(/as lesson/);
  expect(sent("POST", "/api/console/drafts/drf_1/approve")[0]?.body).toEqual({});
  expect(gets("/api/console/drafts")).toBeGreaterThanOrEqual(2);
  expect(screen.queryByRole("button", { name: "Approve as drafted" })).toBeNull();
});

test("approving an edited draft into another playbook sends the text and the playbook", async () => {
  routes["GET /api/console/drafts"] = () => Response.json([draft()]);
  routes["POST /api/console/drafts/drf_1/approve"] = () =>
    Response.json({ draft: draft({ status: "approved" }), lesson: lesson("les_new", "x") });
  renderConsole();
  fireEvent.click(await screen.findByRole("button", { name: /Waiting for a person/ }));
  fireEvent.change(screen.getByLabelText("Lesson text"), {
    target: { value: "  Count the distinct cards before calling it card testing.  " },
  });
  fireEvent.change(screen.getByLabelText("Playbook"), { target: { value: "general" } });
  fireEvent.click(screen.getByRole("button", { name: "Approve edited lesson" }));
  await waitFor(() => expect(sent("POST", "/api/console/drafts/drf_1/approve")).toHaveLength(1));
  expect(sent("POST", "/api/console/drafts/drf_1/approve")[0]?.body).toEqual({
    text: "Count the distinct cards before calling it card testing.",
    playbook: "general",
  });
});

test("a draft with no text can be written by a person", async () => {
  routes["GET /api/console/drafts"] = () =>
    Response.json([draft({ text: null, status: "needs_writing", problem: "the model failed: timeout" })]);
  routes["POST /api/console/drafts/drf_1/approve"] = () =>
    Response.json({ draft: draft({ status: "approved" }), lesson: lesson("les_new", "x") });
  renderConsole();
  fireEvent.click(await screen.findByRole("button", { name: /Needs writing/ }));
  expect(screen.getByRole("heading", { name: "Write the lesson" })).toBeTruthy();
  const detail = screen.getByRole("region", { name: "Lesson draft for case case_0001" });
  expect(within(detail).getByText("the model failed: timeout")).toBeTruthy();
  const save = screen.getByRole("button", { name: "Save as a lesson" }) as HTMLButtonElement;
  expect(save.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Lesson text"), { target: { value: "One card, many failures: card testing." } });
  fireEvent.click(save);
  await waitFor(() => expect(sent("POST", "/api/console/drafts/drf_1/approve")).toHaveLength(1));
  expect(sent("POST", "/api/console/drafts/drf_1/approve")[0]?.body).toEqual({
    text: "One card, many failures: card testing.",
  });
});

test("rejecting a draft sends the note and refreshes the queue", async () => {
  let stored = draft();
  routes["GET /api/console/drafts"] = () => Response.json([stored]);
  routes["POST /api/console/drafts/drf_1/reject"] = () => {
    stored = draft({ status: "rejected", decided_at: AT, note: "Too specific." });
    return Response.json(stored);
  };
  renderConsole();
  fireEvent.click(await screen.findByRole("button", { name: /Waiting for a person/ }));
  fireEvent.change(screen.getByLabelText("Note on rejecting (optional)"), { target: { value: "Too specific." } });
  fireEvent.click(screen.getByRole("button", { name: "Reject draft" }));
  await screen.findByText(/^Rejected at/);
  expect(sent("POST", "/api/console/drafts/drf_1/reject")[0]?.body).toEqual({ note: "Too specific." });
  expect(gets("/api/console/drafts")).toBeGreaterThanOrEqual(2);
});

test("a refused approval shows the server's detail", async () => {
  routes["GET /api/console/drafts"] = () => Response.json([draft()]);
  routes["POST /api/console/drafts/drf_1/approve"] = () =>
    Response.json({ detail: "the lesson copies text from the case (Ada Lovelace)" }, { status: 422 });
  renderConsole();
  fireEvent.click(await screen.findByRole("button", { name: /Waiting for a person/ }));
  fireEvent.click(screen.getByRole("button", { name: "Approve as drafted" }));
  expect((await screen.findByRole("alert")).textContent).toBe("the lesson copies text from the case (Ada Lovelace)");
});

// --- playbooks ---

function playbookRoutes() {
  routes["GET /api/console/playbooks"] = () => Response.json(playbooks());
  routes["GET /api/console/playbooks/R1/versions"] = () => Response.json(VERSIONS);
}

test("playbooks list with versions and tokens; lessons say where they came from", async () => {
  playbookRoutes();
  renderConsole("playbooks");
  const nav = await screen.findByRole("navigation", { name: "Playbooks" });
  expect(within(nav).getAllByRole("button")).toHaveLength(6);
  expect(within(nav).getAllByRole("button")[0]?.textContent).toContain("40/600 tokens");
  expect(within(nav).getAllByRole("button")[0]?.textContent).toContain("v3");
  const lessons = screen.getAllByRole("listitem", { name: /^Lesson \d$/ });
  expect(lessons[0]?.textContent).toContain("Written by a person");
  expect(lessons[1]?.textContent).toContain("AI draft approved by a person, from case case_0042");
  fireEvent.click(within(nav).getByRole("button", { name: /General/ }));
  expect(await screen.findByRole("heading", { name: "General" })).toBeTruthy();
});

test("adding a lesson posts its text and refreshes the playbooks", async () => {
  playbookRoutes();
  routes["POST /api/console/playbooks/R1/lessons"] = () => Response.json(lesson("les_4", "New one."), { status: 201 });
  renderConsole("playbooks");
  fireEvent.change(await screen.findByLabelText("New lesson"), { target: { value: "Check the account's age first." } });
  fireEvent.click(screen.getByRole("button", { name: "Add lesson" }));
  await waitFor(() => expect(gets("/api/console/playbooks")).toBeGreaterThanOrEqual(2));
  expect(sent("POST", "/api/console/playbooks/R1/lessons")[0]?.body).toEqual({ text: "Check the account's age first." });
  expect((screen.getByLabelText("New lesson") as HTMLTextAreaElement).value).toBe("");
});

test("a refused lesson shows the server's detail", async () => {
  playbookRoutes();
  routes["POST /api/console/playbooks/R1/lessons"] = () =>
    Response.json(
      { detail: "the lesson contains an ID, fingerprint or address (acc_000201); a lesson must be about the pattern, not one case" },
      { status: 422 },
    );
  renderConsole("playbooks");
  fireEvent.change(await screen.findByLabelText("New lesson"), { target: { value: "Watch acc_000201." } });
  fireEvent.click(screen.getByRole("button", { name: "Add lesson" }));
  expect((await screen.findByRole("alert")).textContent).toContain("the lesson contains an ID");
});

test("a lesson can be switched off, edited, moved and deleted", async () => {
  playbookRoutes();
  routes["PATCH /api/console/playbooks/R1/lessons/les_1"] = (body) =>
    Response.json({ ...R1_LESSONS[0], ...(body as object) });
  routes["PUT /api/console/playbooks/R1/order"] = () => Response.json(playbook("R1"));
  routes["DELETE /api/console/playbooks/R1/lessons/les_3"] = () => new Response(null, { status: 204 });
  renderConsole("playbooks");

  fireEvent.click(await screen.findByRole("switch", { name: "Lesson 1 on" }));
  await waitFor(() => expect(sent("PATCH", "/api/console/playbooks/R1/lessons/les_1")).toHaveLength(1));
  expect(sent("PATCH", "/api/console/playbooks/R1/lessons/les_1")[0]?.body).toEqual({ enabled: false });

  const first = screen.getAllByRole("listitem", { name: /^Lesson \d$/ })[0]!;
  fireEvent.click(within(first).getByRole("button", { name: "Edit" }));
  fireEvent.change(screen.getByLabelText("Edit lesson 1"), { target: { value: "Look at the account's age." } });
  fireEvent.click(within(first).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent("PATCH", "/api/console/playbooks/R1/lessons/les_1")).toHaveLength(2));
  expect(sent("PATCH", "/api/console/playbooks/R1/lessons/les_1")[1]?.body).toEqual({
    text: "Look at the account's age.",
  });

  fireEvent.click(screen.getByRole("button", { name: "Move lesson 1 down" }));
  await waitFor(() => expect(sent("PUT", "/api/console/playbooks/R1/order")).toHaveLength(1));
  expect(sent("PUT", "/api/console/playbooks/R1/order")[0]?.body).toEqual({ lesson_ids: ["les_2", "les_1", "les_3"] });
  expect((screen.getByRole("button", { name: "Move lesson 1 up" }) as HTMLButtonElement).disabled).toBe(true);

  const third = screen.getAllByRole("listitem", { name: /^Lesson \d$/ })[2]!;
  fireEvent.click(within(third).getByRole("button", { name: "Delete" }));
  expect(sent("DELETE", "/api/console/playbooks/R1/lessons/les_3")).toHaveLength(0); // asks first
  fireEvent.click(within(third).getByRole("button", { name: "Yes, delete" }));
  await waitFor(() => expect(sent("DELETE", "/api/console/playbooks/R1/lessons/les_3")).toHaveLength(1));
  expect(gets("/api/console/playbooks")).toBeGreaterThanOrEqual(4);
});

test("a past version can be viewed read-only and restored", async () => {
  playbookRoutes();
  routes["GET /api/console/playbooks/R1/versions/1"] = () =>
    Response.json(playbook("R1", { version: 1, lessons: [lesson("les_1", "The very first lesson.")] }));
  routes["POST /api/console/playbooks/R1/restore"] = () => Response.json(playbook("R1", { version: 4 }));
  renderConsole("playbooks");
  const versions = await screen.findByRole("region", { name: "Versions" });
  await within(versions).findByText("v1");
  expect((within(versions).getByRole("button", { name: "Restore version 3" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(within(versions).getByRole("button", { name: "View version 1" }));
  const view = await screen.findByRole("region", { name: "Version 1, read-only" });
  expect(await within(view).findByText("The very first lesson.")).toBeTruthy();
  expect(within(view).queryByRole("button", { name: "Edit" })).toBeNull();
  fireEvent.click(within(versions).getByRole("button", { name: "Restore version 1" }));
  await waitFor(() => expect(sent("POST", "/api/console/playbooks/R1/restore")).toHaveLength(1));
  expect(sent("POST", "/api/console/playbooks/R1/restore")[0]?.body).toEqual({ version: 1 });
  await waitFor(() => expect(screen.queryByRole("region", { name: "Version 1, read-only" })).toBeNull());
  await waitFor(() => expect(gets("/api/console/playbooks/R1/versions")).toBeGreaterThanOrEqual(2));
});

// --- settings ---

test("settings are grouped and can be saved and reset", async () => {
  let budget = setting({ value: 50 });
  routes["GET /api/console/settings"] = () =>
    Response.json([
      budget,
      setting({
        name: "spare_budget_share",
        label: "Spare budget share for low flags",
        kind: "float",
        minimum: 0,
        maximum: 1,
        value: 0.5,
        default: 0.5,
      }),
      setting({ name: "memory_top_k", label: "Similar cases shown", group: "Memory", value: 3, default: 3 }),
    ]);
  routes["PUT /api/console/settings/daily_investigation_budget"] = (body) => {
    budget = setting({ value: (body as { value: number }).value, overridden: true });
    return Response.json(budget);
  };
  routes["DELETE /api/console/settings/daily_investigation_budget"] = () => {
    budget = setting();
    return Response.json(budget);
  };
  renderConsole("settings");
  expect(await screen.findByRole("region", { name: "Investigations" })).toBeTruthy();
  expect(screen.getByRole("region", { name: "Memory" })).toBeTruthy();
  expect(screen.getByText(/applies at once/)).toBeTruthy();

  const input = screen.getByLabelText("Live investigations a day") as HTMLInputElement;
  expect(input.step).toBe("1");
  expect((screen.getByLabelText("Spare budget share for low flags") as HTMLInputElement).step).toBe("any");
  const item = input.closest("li")!;
  const save = within(item).getByRole("button", { name: "Save" }) as HTMLButtonElement;
  const reset = within(item).getByRole("button", { name: "Reset to default" }) as HTMLButtonElement;
  expect(save.disabled).toBe(true);
  expect(reset.disabled).toBe(true);

  fireEvent.change(input, { target: { value: "30" } });
  fireEvent.click(save);
  await within(item).findByText("Overridden");
  expect(sent("PUT", "/api/console/settings/daily_investigation_budget")[0]?.body).toEqual({ value: 30 });
  expect(input.value).toBe("30");

  fireEvent.click(within(item).getByRole("button", { name: "Reset to default" }));
  await waitFor(() => expect(within(item).queryByText("Overridden")).toBeNull());
  expect(sent("DELETE", "/api/console/settings/daily_investigation_budget")).toHaveLength(1);
  expect(input.value).toBe("50");
});

test("a refused setting shows the server's detail", async () => {
  routes["GET /api/console/settings"] = () => Response.json([setting()]);
  routes["PUT /api/console/settings/daily_investigation_budget"] = () =>
    Response.json({ detail: "Live investigations a day must be a whole number" }, { status: 422 });
  renderConsole("settings");
  fireEvent.change(await screen.findByLabelText("Live investigations a day"), { target: { value: "2.5" } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  expect((await screen.findByRole("alert")).textContent).toBe("Live investigations a day must be a whole number");
});

// --- memory ---

test("memory filters build the query string", () => {
  expect(memoryQuery({ rule: "", decision: "", reviewer: "", q: " ", offset: 0 })).toBe(
    "/api/console/memory?limit=25&offset=0",
  );
  expect(memoryQuery({ rule: "R2", decision: "none", reviewer: "person", q: "shared device", offset: 50 })).toBe(
    "/api/console/memory?rule=R2&decision=none&reviewer=person&q=shared+device&limit=25&offset=50",
  );
});

test("memory shows past cases, labels the simulated reviewer, and filters on the server", async () => {
  const page = (records: MemoryRecord[], total = records.length): MemoryPage => ({ records, total, enabled: true });
  routes["GET /api/console/memory?limit=25&offset=0"] = () => Response.json(page([memoryRecord()], 30));
  routes["GET /api/console/memory?limit=25&offset=25"] = () =>
    Response.json(page([memoryRecord({ case_id: "case_0099" })], 30));
  const filtered = "/api/console/memory?rule=R4&decision=reject&reviewer=simulated&q=card&limit=25&offset=0";
  routes[`GET ${filtered}`] = () => Response.json(page([]));
  renderConsole("memory");

  const table = await screen.findByRole("table");
  expect(table.textContent).toContain("case_0007");
  expect(table.textContent).toContain("simulated reviewer");
  expect(table.textContent).toContain("Restrict account");
  expect(screen.getByText("1 to 1 of 30")).toBeTruthy();
  fireEvent.click(within(table).getByRole("button", { name: "Features" }));
  expect(table.textContent).toContain("failed_deposits");

  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  expect(await screen.findByText("case_0099")).toBeTruthy();

  fireEvent.change(screen.getByLabelText("Rule"), { target: { value: "R4" } });
  fireEvent.change(screen.getByLabelText("Decision"), { target: { value: "reject" } });
  fireEvent.change(screen.getByLabelText("Reviewer"), { target: { value: "simulated" } });
  fireEvent.change(screen.getByLabelText("Search"), { target: { value: "card" } });
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
  expect(await screen.findByText("No past cases match.")).toBeTruthy();
  expect(gets(filtered)).toBe(1);
});

test("memory says when it is off", async () => {
  routes["GET /api/console/memory?limit=25&offset=0"] = () =>
    Response.json({ records: [], total: 0, enabled: false } satisfies MemoryPage);
  renderConsole("memory");
  expect(await screen.findByText(/Memory is off/)).toBeTruthy();
});

// --- change log ---

test("the change log lists changes newest first, with before and after, and filters by area", async () => {
  routes["GET /api/console/changes?limit=200"] = () =>
    Response.json([
      change(),
      change({
        change_id: 2,
        area: "playbook",
        target: "R1",
        summary: "added a lesson to R1",
        before: null,
        after: "Look at the account's age.",
      }),
    ]);
  routes["GET /api/console/changes?area=setting&limit=200"] = () => Response.json([change()]);
  renderConsole("changes");
  const list = await screen.findByRole("list", { name: "Changes, newest first" });
  const items = within(list).getAllByRole("listitem");
  expect(items[0]?.textContent).toContain("added a lesson to R1");
  expect(items[1]?.textContent).toContain("set Live investigations a day to 30");
  expect(items[1]?.textContent).toContain("2026-12-22 10:00:05 UTC");
  expect(within(items[1]!).getByText("Before and after")).toBeTruthy();
  expect(items[1]?.querySelectorAll("pre")[0]?.textContent).toBe("50");

  fireEvent.change(screen.getByLabelText("Area"), { target: { value: "setting" } });
  await waitFor(() => expect(within(screen.getByRole("list", { name: "Changes, newest first" })).getAllByRole("listitem")).toHaveLength(1));
  expect(gets("/api/console/changes?area=setting&limit=200")).toBe(1);
});

test("a change made in one section refreshes the change log", async () => {
  routes["GET /api/console/changes?limit=200"] = () => Response.json([]);
  routes["GET /api/console/settings"] = () => Response.json([setting()]);
  routes["PUT /api/console/settings/daily_investigation_budget"] = () => Response.json(setting({ value: 40, overridden: true }));
  renderConsole("changes");
  await screen.findByText("No changes yet.");
  fireEvent.click(screen.getByRole("tab", { name: "Settings" }));
  fireEvent.change(await screen.findByLabelText("Live investigations a day"), { target: { value: "40" } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent("PUT", "/api/console/settings/daily_investigation_budget")).toHaveLength(1));
  await act(async () => {
    fireEvent.click(screen.getByRole("tab", { name: "Change log" }));
  });
  await waitFor(() => expect(gets("/api/console/changes?limit=200")).toBeGreaterThanOrEqual(2));
});

// --- the visitor's own model key ---

class OpenEventSource {
  static last: OpenEventSource | null = null;
  url: string;
  readyState = 0;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  listeners: Record<string, ((message: MessageEvent<string>) => void)[]> = {};
  constructor(url: string) {
    this.url = url;
    OpenEventSource.last = this;
  }
  addEventListener(kind: string, listener: (message: MessageEvent<string>) => void) {
    (this.listeners[kind] ??= []).push(listener);
  }
  close() {}
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
  emit(kind: string, data: unknown) {
    for (const listener of this.listeners[kind] ?? []) listener({ data: JSON.stringify(data) } as MessageEvent<string>);
  }
}

const KEY_STATUS = {
  visitor_keys_allowed: true,
  visitor_key_providers: [{ id: "gemini", label: "Gemini", model: "gemini-4-hydrogen" }],
  visitor_key_investigations: 50,
  your_key: null,
};

test("the console holds the tab's model key, so drafts and proposal rounds can run on it", async () => {
  vi.stubGlobal("EventSource", OpenEventSource);
  window.sessionStorage.setItem("casefile.modelKey", "AIza-a-key-the-visitor-lent-earlier");
  window.sessionStorage.setItem("casefile.modelKeyProvider", "gemini");
  routes["GET /api/console/drafts"] = () => Response.json([]);
  try {
    renderConsole();
    const stream = OpenEventSource.last!;
    // A quiet stream: status and cases only, under this page's own visitor ID.
    const visitor = /^\/api\/stream\?visitor=([\w-]+)&quiet=true$/.exec(stream.url)?.[1];
    expect(visitor).toBeTruthy();

    routes[`PUT /api/model-key/${visitor}`] = () =>
      Response.json({ active: true, provider: "Gemini", model: "gemini-4-hydrogen", left: 49, note: null });
    act(() => stream.open());
    await waitFor(() => expect(sent("PUT", `/api/model-key/${visitor}`)).toHaveLength(1));
    expect(sent("PUT", `/api/model-key/${visitor}`)[0]?.body).toEqual({
      key: "AIza-a-key-the-visitor-lent-earlier",
      provider: "gemini",
    });

    act(() => stream.emit("status", KEY_STATUS));
    expect(await screen.findByRole("button", { name: "Use your own model key" })).toBeTruthy();
    expect(screen.getByText(/lesson drafts and rounds of rule proposals run on it/)).toBeTruthy();
  } finally {
    window.sessionStorage.clear();
  }
});
