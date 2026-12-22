// State that lives only in the console page: the open tab, what is selected, filters and the
// text people are typing. Kept here so switching tabs does not lose an unsaved edit. Data from
// the server lives in TanStack Query (queries.ts), never here.
import { create } from "zustand";
import type { Area, Decision, Reviewer, RuleMode } from "./types";

export type Tab = "lessons" | "playbooks" | "rules" | "proposals" | "memory" | "settings" | "changes";

export const TABS: { id: Tab; label: string }[] = [
  { id: "lessons", label: "Lesson queue" },
  { id: "playbooks", label: "Playbooks" },
  { id: "rules", label: "Rules" },
  { id: "proposals", label: "Proposals" },
  { id: "memory", label: "Memory" },
  { id: "settings", label: "Settings" },
  { id: "changes", label: "Change log" },
];

export const MEMORY_PAGE = 25;

export type MemoryFilters = {
  rule: string;
  decision: Decision | "none" | "";
  reviewer: Reviewer | "";
  q: string;
  offset: number;
};

// A person's version of a draft before they approve it.
export type DraftEdit = { text: string; playbook: string };

// A person's version of a proposed change before they approve it: the definition as JSON text
// (new and edited rules) or the value (thresholds), and the mode a new rule starts in.
export type ChangeEdit = { text: string; mode: Exclude<RuleMode, "off">; note: string };

// The key of a proposed change: proposal_id/change_id, as the backend writes it.
export const changeKey = (proposalId: string, changeId: string) => `${proposalId}/${changeId}`;

type State = {
  tab: Tab;
  draft: string | null;
  playbook: string;
  // A past version of the selected playbook, shown read-only.
  viewing: number | null;
  memory: MemoryFilters;
  area: Area | "";
  draftEdits: Record<string, DraftEdit>;
  lessonEdits: Record<string, string>;
  newLesson: Record<string, string>;
  settingEdits: Record<string, string>;
  rule: string;
  // A data rule's definition as JSON text, being edited.
  ruleEdits: Record<string, string>;
  // The proposal opened from the library (or from a rule that came from one).
  proposal: string | null;
  changeEdits: Record<string, ChangeEdit>;
};

type Actions = {
  setTab: (tab: Tab) => void;
  selectDraft: (draftId: string | null) => void;
  selectPlaybook: (name: string) => void;
  view: (version: number | null) => void;
  filterMemory: (change: Partial<Omit<MemoryFilters, "offset">>) => void;
  pageMemory: (offset: number) => void;
  setArea: (area: Area | "") => void;
  editDraft: (draftId: string, edit: DraftEdit | null) => void;
  editLesson: (lessonId: string, text: string | null) => void;
  writeNewLesson: (playbook: string, text: string) => void;
  editSetting: (name: string, value: string | null) => void;
  selectRule: (ruleId: string) => void;
  editRule: (ruleId: string, text: string | null) => void;
  openProposal: (proposalId: string | null) => void;
  editChange: (key: string, edit: ChangeEdit | null) => void;
};

export const INITIAL: State = {
  tab: "lessons",
  draft: null,
  playbook: "R1",
  viewing: null,
  memory: { rule: "", decision: "", reviewer: "", q: "", offset: 0 },
  area: "",
  draftEdits: {},
  lessonEdits: {},
  newLesson: {},
  settingEdits: {},
  rule: "R1",
  ruleEdits: {},
  proposal: null,
  changeEdits: {},
};

function without<T>(record: Record<string, T>, key: string): Record<string, T> {
  const copy = { ...record };
  delete copy[key];
  return copy;
}

export const useConsole = create<State & Actions>()((set) => ({
  ...INITIAL,
  setTab: (tab) => set({ tab }),
  selectDraft: (draft) => set({ draft }),
  selectPlaybook: (playbook) => set({ playbook, viewing: null }),
  view: (viewing) => set({ viewing }),
  // A new filter starts again at the first page.
  filterMemory: (change) => set((state) => ({ memory: { ...state.memory, ...change, offset: 0 } })),
  pageMemory: (offset) => set((state) => ({ memory: { ...state.memory, offset } })),
  setArea: (area) => set({ area }),
  editDraft: (draftId, edit) =>
    set((state) => ({
      draftEdits: edit === null ? without(state.draftEdits, draftId) : { ...state.draftEdits, [draftId]: edit },
    })),
  editLesson: (lessonId, text) =>
    set((state) => ({
      lessonEdits: text === null ? without(state.lessonEdits, lessonId) : { ...state.lessonEdits, [lessonId]: text },
    })),
  writeNewLesson: (playbook, text) => set((state) => ({ newLesson: { ...state.newLesson, [playbook]: text } })),
  editSetting: (name, value) =>
    set((state) => ({
      settingEdits: value === null ? without(state.settingEdits, name) : { ...state.settingEdits, [name]: value },
    })),
  selectRule: (rule) => set({ rule }),
  editRule: (ruleId, text) =>
    set((state) => ({
      ruleEdits: text === null ? without(state.ruleEdits, ruleId) : { ...state.ruleEdits, [ruleId]: text },
    })),
  openProposal: (proposal) => set({ proposal }),
  editChange: (key, edit) =>
    set((state) => ({
      changeEdits: edit === null ? without(state.changeEdits, key) : { ...state.changeEdits, [key]: edit },
    })),
}));
