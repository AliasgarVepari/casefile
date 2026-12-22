// Mirrors the backend's models (backend/app/domain and app/runtime.py). Times are ISO 8601 UTC.

export type PriceSource = "live" | "simulated";
// Who investigates new cases: the real model, replays of recorded runs, the test fake, or nobody.
export type AgentMode = "live" | "recorded" | "scripted" | "off";

// A provider whose keys the site takes, and the model such a key is used with.
export type KeyProvider = { id: string; label: string; model: string };

// What one visitor is told about the model key they lent the site. Never the key itself.
export type KeyState = {
  active: boolean;
  // Whose key it is and the model it pays for, while the site holds it.
  provider?: string | null;
  model?: string | null;
  // Investigations it will still pay for.
  left: number | null;
  // Why it is paused or gone.
  note: string | null;
};

export type WorldStatus = {
  accounts: number;
  events_stored: number;
  events_per_second: number;
  ticks_stored: number;
  price_source: PriceSource | null;
  symbols: string[];
  scenarios_running: number;
  // Scenario levels: the run's current one, how many there are, and how many more scenarios
  // until the next (null at the top, or when the level is fixed).
  scenario_level: number;
  scenario_levels: number;
  next_level_in: number | null;
  flags_open: number;
  agent: AgentMode;
  model: string | null;
  // Why the live model is not investigating, when it is not.
  agent_note: string | null;
  // Live investigations left today (null with no model key).
  live_budget_left: number | null;
  // Whether a visitor may lend the site their own model key, the providers it may be for, how
  // many investigations one key pays for, and how many keys are lent now.
  visitor_keys_allowed: boolean;
  visitor_key_providers?: KeyProvider[];
  visitor_key_investigations: number;
  visitor_keys: number;
  // Whether live investigations are being paid for by a visitor's key right now.
  on_visitor_key: boolean;
  // About the key of the visitor reading this stream; null if they have not lent one.
  your_key: KeyState | null;
  cases: Record<string, number>;
};

export type Health = { status: "ok"; version: string; world: WorldStatus | null };

export type PlatformEvent = {
  event_id: string;
  type: string;
  account_id: string;
  occurred_at: string;
  payload: Record<string, unknown>;
};

export type Tick = {
  symbol: string;
  quote: number;
  bid: number;
  ask: number;
  epoch: number;
  pip_size: number;
  source: PriceSource;
};

export type Severity = "low" | "medium" | "high";

export type Flag = {
  flag_id: string;
  // R1 to R5 (code), or N1, N2 and on (rules approved from an AI proposal).
  rule_id: string;
  account_ids: string[];
  triggering_event_ids: string[];
  severity: Severity;
  reason: string;
  created_at: string;
  status: "open" | "superseded" | "closed";
  supersedes: string[];
};

export type CaseStatus =
  | "queued"
  | "investigating"
  | "awaiting_review"
  | "needs_manual"
  | "rate_limited"
  | "superseded"
  | "approved"
  | "rejected";

export type CaseMode = "live" | "recorded" | "scripted";

export type CaseReport = {
  account_ids: string[];
  summary: string;
  timeline: { time: string; description: string; event_ids: string[] }[];
  findings: { claim: string; evidence_event_ids: string[] }[];
  typology: string;
  innocent_explanation: string;
  confidence: number;
  recommended_action: RecommendedAction;
};

export type TraceEntry = {
  kind: "model" | "tool" | "validation";
  name: string;
  arguments: Record<string, unknown>;
  summary: string;
  duration_ms: number;
  input_tokens: number | null;
  output_tokens: number | null;
  error: string | null;
};

export type RecommendedAction =
  | "no_action"
  | "monitor"
  | "request_documents"
  | "hold_withdrawal"
  | "restrict_account"
  | "escalate";

// A simulated action applied when a person approved the case file.
export type AppliedAction = { kind: RecommendedAction; account_id: string; event_id: string | null };

export type Review = {
  decision: "approve" | "reject";
  reason: string | null;
  reviewed_at: string;
  actions: AppliedAction[];
};

export type CaseFile = {
  case_id: string;
  flag_id: string;
  flag: Flag;
  status: CaseStatus;
  created_at: string;
  updated_at: string;
  mode: CaseMode | null;
  model: string | null;
  report: CaseReport | null;
  errors: string[];
  trace: TraceEntry[];
  finished_at?: string | null;
  review?: Review | null;
};

export type ScenarioInfo = {
  id: string;
  name: string;
  description: string;
  kind: "fraud" | "look_alike";
  // Offered once the run reaches this level.
  level: number;
};

export type Injected = {
  run_id: string;
  scenario: string;
  name: string;
  accounts: string[];
  started_at: string;
};

export type Rate = { hits: number; total: number; value: number | null };

// GET /api/scorecard (backend app/scoring/scorecard.py, where each measure is defined).
export type Scorecard = {
  fraud_runs: number;
  look_alike_runs: number;
  flags: number;
  rule_recall: Rate;
  rule_precision: Rate;
  high_flag_precision: Rate;
  typology_accuracy: Rate;
  false_alarm_rate: Rate;
  first_pass_valid: Rate;
  median_seconds_to_case_file: number | null;
  timed_cases: number;
  investigations: number;
  avg_tokens_per_case: number | null;
  avg_cost_per_case_usd: number | null;
  priced: boolean;
  agent_modes: Record<string, number>;
};
