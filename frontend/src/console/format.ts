// Wording shared by the console's sections.
import type { Area, Cause, ChangeKind, ChangeStatus, DraftStatus, Known, Lesson, ProposalStatus, RuleMode, TriggerKind } from "./types";

// The playbooks the backend keeps (app/learning/playbooks.py), in its order.
export const PLAYBOOK_TITLES: Record<string, string> = {
  R1: "R1 low-trade cash-out",
  R2: "R2 linked new accounts",
  R3: "R3 mirror trading",
  R4: "R4 card testing",
  R5: "R5 account takeover",
  general: "General",
};

export const LESSON_MAX_CHARS = 300;

export const DRAFT_STATUS_LABELS: Record<DraftStatus, string> = {
  waiting: "Waiting for a person",
  needs_writing: "Needs writing",
  approved: "Approved",
  rejected: "Rejected",
};

// Drafts that need a person come first: those with text, then those without.
export const DRAFT_ORDER: Record<DraftStatus, number> = { waiting: 0, needs_writing: 1, approved: 2, rejected: 2 };

export const AREA_LABELS: Record<Area, string> = {
  setting: "Settings",
  playbook: "Playbooks",
  draft: "Lesson drafts",
  rule: "Rules",
};

// Date and time to the second, in UTC.
export function when(iso: string | null | undefined): string {
  if (!iso) return "–";
  return `${iso.slice(0, 10)} ${iso.slice(11, 19)} UTC`;
}

// Where a lesson came from. A lesson the AI drafted is never shown as a person's own words.
export function lessonSource(lesson: Pick<Lesson, "source" | "case_id">): string {
  const who = lesson.source === "draft" ? "AI draft approved by a person" : "Written by a person";
  return lesson.case_id ? `${who}, from case ${lesson.case_id}` : who;
}

export function plainValue(value: unknown): string {
  if (value === null || value === undefined) return "none";
  if (typeof value === "string") return value;
  return JSON.stringify(value, null, 2);
}

export function settingNumber(value: number): string {
  return Number.isInteger(value) ? String(value) : String(Number(value.toFixed(6)));
}

// --- rules and proposals ---

export const RULE_MODE_LABELS: Record<RuleMode, string> = {
  live: "Live",
  dry_run: "Dry run",
  off: "Off",
};

export const CHANGE_KIND_LABELS: Record<ChangeKind, string> = {
  new_rule: "New rule",
  edit_rule: "Edit a rule",
  threshold: "Change a threshold",
  switch_off: "Switch a rule off",
};

export const CHANGE_STATUS_LABELS: Record<ChangeStatus, string> = {
  waiting: "Waiting for a person",
  approved: "Approved",
  rejected: "Rejected",
  merged: "Merged",
};

export const PROPOSAL_STATUS_LABELS: Record<ProposalStatus, string> = {
  waiting: "Waiting for a person",
  decided: "Decided",
  merged: "Merged",
  failed: "Failed",
};

export const TRIGGER_LABELS: Record<TriggerKind, string> = {
  time: "By time",
  events: "By total events",
  investigated: "By investigated cases",
  reviewed: "By reviewed cases",
};

export const CAUSE_LABELS: Record<Cause, string> = { ...TRIGGER_LABELS, manual: "Run by hand" };

// What is known about a flagged group, from a case on the same accounts.
export const KNOWN_LABELS: Record<Known, string> = {
  person_fraud: "A person decided: fraud",
  person_not_fraud: "A person decided: not fraud",
  ai_fraud: "The investigator alone: fraud",
  ai_not_fraud: "The investigator alone: not fraud",
  not_investigated: "Never investigated",
};

// A count with its noun, singular or plural.
export function count(value: number, one: string, many = `${one}s`): string {
  return `${value.toLocaleString("en")} ${value === 1 ? one : many}`;
}

// A definition typed as JSON: the value, or why it does not parse. Code on the server checks the
// rest and lists every problem.
export type Parsed = { ok: true; value: unknown } | { ok: false; error: string };

export function parseJson(text: string): Parsed {
  try {
    return { ok: true, value: JSON.parse(text) as unknown };
  } catch (error) {
    return { ok: false, error: `Not valid JSON: ${error instanceof Error ? error.message : String(error)}` };
  }
}

export function asJson(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

// Arguments on one line, cut short when long.
export function compactJson(value: unknown, max = 240): string {
  const text = JSON.stringify(value) ?? "";
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}
