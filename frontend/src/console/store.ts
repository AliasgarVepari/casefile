// State that lives only in the console page: the open tab, what is selected, filters and the
// text people are typing. Kept here so switching tabs does not lose an unsaved edit. Data from
// the server lives in TanStack Query (queries.ts), never here.
import { create } from "zustand";
import type { Area, Decision, Reviewer } from "./types";

export type Tab = "lessons" | "playbooks" | "memory" | "settings" | "changes";

export const TABS: { id: Tab; label: string }[] = [
  { id: "lessons", label: "Lesson queue" },
  { id: "playbooks", label: "Playbooks" },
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
}));
