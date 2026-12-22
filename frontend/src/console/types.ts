// Mirrors the console's models in the backend (app/api/console.py, app/console/settings.py,
// app/learning/playbooks.py, drafts.py, memory.py, changes.py). Times are ISO 8601 UTC.
import type { CaseReport, PlatformEvent, Severity, TraceEntry } from "../types";

export type SettingView = {
  name: string;
  label: string;
  description: string;
  group: string;
  kind: "int" | "float";
  minimum: number;
  maximum: number;
  value: number;
  // The value without the console: the environment's, or the code's default.
  default: number;
  overridden: boolean;
};

export type LessonSource = "person" | "draft";

export type Lesson = {
  lesson_id: string;
  text: string;
  enabled: boolean;
  // A person wrote it, or a person approved (perhaps edited) the AI's draft.
  source: LessonSource;
  draft_id: string | null;
  // The rejected case the draft was written from.
  case_id: string | null;
  created_at: string;
  updated_at: string;
};

export type Playbook = {
  name: string;
  title: string;
  // 0: nothing written yet.
  version: number;
  lessons: Lesson[];
  created_at: string | null;
  note: string;
  max_tokens: number;
  tokens: number;
};

export type VersionInfo = {
  version: number;
  created_at: string;
  note: string;
  lessons: number;
  enabled: number;
};

export type DraftStatus = "waiting" | "needs_writing" | "approved" | "rejected";

// Everything the drafting AI was shown, kept when the draft was made.
export type DraftCase = {
  flag: { flag_id: string; rule_id: string; severity: Severity; reason: string; account_ids: string[] };
  accounts: { account_id: string; display_name: string }[];
  case_file: CaseReport;
  // The investigator's model.
  model: string | null;
  playbooks: Record<string, number>;
  steps: TraceEntry[];
  cited_events: PlatformEvent[];
  review: { decision: "approve" | "reject"; reason: string | null; reviewed_at: string };
};

export type Draft = {
  draft_id: string;
  case_id: string;
  rule_id: string;
  // The playbook the AI chose: the rule's or the general one.
  playbook: string;
  text: string | null;
  status: DraftStatus;
  // Why there is no usable text, when there is none.
  problem: string | null;
  // The drafting model and what it used.
  model: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  created_at: string;
  decided_at: string | null;
  lesson_id: string | null;
  note: string | null;
  case: DraftCase;
  world: string[];
};

export type Approved = { draft: Draft; lesson: Lesson };

export type Decision = "approve" | "reject";
export type Reviewer = "person" | "simulated";

export type MemoryRecord = {
  case_id: string;
  rule_id: string;
  severity: Severity;
  flag_reason: string;
  features: Record<string, number>;
  typology: string;
  recommended_action: string;
  confidence: number;
  model: string | null;
  playbooks: Record<string, number>;
  investigated_at: string;
  decision: Decision | null;
  reason: string | null;
  reviewer: Reviewer | null;
  reviewed_at: string | null;
};

export type MemoryPage = { records: MemoryRecord[]; total: number; enabled: boolean };

export type Area = "setting" | "playbook" | "draft" | "rule";

export type Change = {
  change_id: number;
  at: string;
  area: Area;
  // What changed: a setting's name, a playbook, a draft's ID.
  target: string;
  summary: string;
  before: unknown;
  after: unknown;
};

// --- rules (app/learning/rules.py, app/detection/language.py) ---

export type RuleMode = "live" | "dry_run" | "off";
export type RuleKind = "builtin" | "data";

export type EventType =
  | "account_opened"
  | "login"
  | "credentials_changed"
  | "deposit_attempt"
  | "bonus_credited"
  | "trade_opened"
  | "trade_settled"
  | "withdrawal_requested";

export type GroupBy = "account" | "device" | "ip" | "instrument" | "symbol" | "all";
export type TestOp = "==" | "!=" | "<" | "<=" | ">" | ">=" | "in";
export type CompareOp = "<" | "<=" | ">" | ">=" | "==";

// One test on an event's field, such as status == failed.
export type RuleTest = { field: string; op: TestOp; value: number | boolean | string | string[] };

export type Measure = {
  of: "count" | "sum" | "distinct";
  event: EventType;
  field?: string | null;
  where?: RuleTest[];
};

// measure (divided by `per`, when given) compared with a value.
export type Condition = { measure: Measure; per?: Measure | null; op: CompareOp; value: number };

export type RuleDefinition = {
  name: string;
  description: string;
  typology: string;
  on: EventType;
  group_by: GroupBy;
  window_s: number;
  conditions: Condition[];
  severity?: Severity;
  high_if?: Condition[];
};

export type RuleVersion = {
  rule_id: string;
  kind: RuleKind;
  version: number;
  name: string;
  mode: RuleMode;
  typology: string;
  // A data rule's definition; `text` is the rule in words, written by code.
  definition: RuleDefinition | null;
  // A built-in rule's thresholds when this version was made.
  thresholds: Record<string, number>;
  text: string;
  created_at: string | null;
  note: string;
  // The proposal it came from, when it did.
  proposal_id: string | null;
};

export type RuleSummary = RuleVersion & { dry_runs: number };

export type DryRunFlag = {
  flag_id: string;
  rule_id: string;
  account_ids: string[];
  triggering_event_ids: string[];
  severity: Severity;
  reason: string;
  created_at: string;
};

// What a rule in dry run would have flagged. It raised no flag.
export type DryRun = { rule_id: string; version: number; flag: DryRunFlag; recorded_at: string };

export type DryRuns = { dry_runs: DryRun[]; total: number };

export type Collected = {
  events: number;
  accounts: number;
  cases: number;
  max_events: number;
  first_event_at: string | null;
  last_event_at: string | null;
  // Ever collected: they only go up.
  totals: Record<string, number>;
};

// --- backtests (app/learning/backtest.py) ---

export type ChangeKind = "new_rule" | "edit_rule" | "threshold" | "switch_off";

export type Known = "person_fraud" | "person_not_fraud" | "ai_fraud" | "ai_not_fraud" | "not_investigated";

export type Outcomes = {
  groups: number;
  accounts: number;
  high: number;
  medium: number;
  low: number;
  person_fraud: number;
  person_not_fraud: number;
  ai_fraud: number;
  ai_not_fraud: number;
  not_investigated: number;
  also_flagged_by_others: number;
};

export type Example = {
  severity: string;
  account_ids: string[];
  at: string;
  reason: string;
  events: number;
  known: Known;
};

export type BacktestResult = {
  kind: ChangeKind;
  rule_id: string;
  events: number;
  accounts_seen: number;
  first_event_at: string | null;
  last_event_at: string | null;
  flagged: Outcomes;
  gained: Outcomes;
  lost: Outcomes;
  examples_gained: Example[];
  examples_lost: Example[];
  took_s: number;
  note: string;
};

export type BacktestRequest = {
  kind: ChangeKind;
  rule_id?: string | null;
  definition?: unknown;
  setting?: string | null;
  value?: number | null;
};

// --- rule proposals (app/learning/proposals.py) ---

export type TriggerKind = "time" | "events" | "investigated" | "reviewed";
export type Cause = TriggerKind | "manual";
export type ChangeStatus = "waiting" | "approved" | "rejected" | "merged";
export type ProposalStatus = "waiting" | "decided" | "merged" | "failed";

// One change in a proposal. Named so as not to clash with the change log's Change.
export type ProposedChange = {
  change_id: string;
  kind: ChangeKind;
  // The rule changed; for a new rule, set on approval.
  rule_id: string | null;
  definition: RuleDefinition | null;
  // threshold: a detection setting, its value then and the proposed value.
  setting: string | null;
  value: number | null;
  current: number | null;
  // Written by the AI: never a statistic.
  reasoning: string;
  backtest: BacktestResult | null;
  // Why code refused it: it cannot be approved as it stands.
  problem: string | null;
  status: ChangeStatus;
  // The earlier proposals' changes this one carries on, as proposal_id/change_id.
  carries: string[];
  decided_at: string | null;
  note: string | null;
  // What approving it did, in words.
  applied: string | null;
  edited: boolean;
};

export type Conflict = { target: string; description: string; changes: string[] };

export type Step = { tool: string; arguments: Record<string, unknown>; summary: string; error: boolean };

export type Proposal = {
  proposal_id: string;
  created_at: string;
  cause: Cause;
  status: ProposalStatus;
  summary: string | null;
  changes: ProposedChange[];
  merged_from: string[];
  merged_into: string | null;
  conflicts: Conflict[];
  model: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  steps: Step[];
  problem: string | null;
  // The collected data the round read: events, accounts, cases, from, to.
  data: Record<string, unknown>;
};

export type Schedule = {
  trigger: TriggerKind;
  every: number;
  since: string | null;
  totals_since: Record<string, number>;
  last_round_at: string | null;
};

export type RoundView = {
  running: boolean;
  // The last round's problem, when it had one.
  problem: string | null;
  schedule: Schedule;
  progress: number;
  due_in: string;
  unit: string;
  rounds_left_today: number;
  // Per trigger: lowest, highest, unit.
  ranges: Record<TriggerKind, [number, number, string]>;
};

export type Decided = { proposal: Proposal; change: ProposedChange };
