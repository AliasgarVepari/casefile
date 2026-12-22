// Wording shared by the console's sections.
import type { Area, DraftStatus, Lesson } from "./types";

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
