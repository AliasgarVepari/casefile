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
