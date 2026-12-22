// The console's server data, through TanStack Query. Every change invalidates what it affects,
// so the page shows the server's state rather than a guess at it.
import { QueryClient, useMutation, useQuery, useQueryClient, type QueryKey } from "@tanstack/react-query";
import { ApiError, deleteJson, deleteRequest, getJson, patchJson, postJson, putJson } from "../api";
import { MEMORY_PAGE, type MemoryFilters } from "./store";
import type {
  Approved,
  Area,
  BacktestRequest,
  BacktestResult,
  Change,
  Collected,
  Decided,
  Draft,
  DryRuns,
  Lesson,
  MemoryPage,
  Playbook,
  Proposal,
  RoundView,
  RuleMode,
  RuleSummary,
  RuleVersion,
  SettingView,
  TriggerKind,
  VersionInfo,
} from "./types";

export const BASE = "/api/console";

export function newConsoleClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: true }, mutations: { retry: false } },
  });
}

export const KEYS = {
  drafts: ["drafts"],
  playbooks: ["playbooks"],
  versions: (name: string) => ["playbooks", name, "versions"],
  version: (name: string, version: number) => ["playbooks", name, "version", version],
  memory: (filters: MemoryFilters) => ["memory", filters],
  settings: ["settings"],
  changes: (area: Area | "") => ["changes", area],
  allChanges: ["changes"],
  rules: ["rules"],
  ruleVersions: (ruleId: string) => ["rules", ruleId, "versions"],
  dryRuns: (ruleId: string) => ["rules", ruleId, "dry-runs"],
  collected: ["collected"],
  proposals: ["proposals"],
  round: ["proposals-round"],
} as const;

const path = (value: string) => encodeURIComponent(value);

// The memory request for these filters: only the filters that are set, then the page.
export function memoryQuery(filters: MemoryFilters): string {
  const params = new URLSearchParams();
  if (filters.rule) params.set("rule", filters.rule);
  if (filters.decision) params.set("decision", filters.decision);
  if (filters.reviewer) params.set("reviewer", filters.reviewer);
  if (filters.q.trim()) params.set("q", filters.q.trim());
  params.set("limit", String(MEMORY_PAGE));
  params.set("offset", String(filters.offset));
  return `${BASE}/memory?${params.toString()}`;
}

export function changesQuery(area: Area | ""): string {
  return area ? `${BASE}/changes?area=${area}&limit=200` : `${BASE}/changes?limit=200`;
}

export function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return error instanceof Error ? error.message : "Request failed";
}

// Drafts change by themselves (a reviewer rejects a case on the main page), so look again now
// and then while the page is open.
const DRAFTS_REFRESH_MS = 15_000;

export function useDrafts() {
  return useQuery({
    queryKey: KEYS.drafts,
    queryFn: ({ signal }) => getJson<Draft[]>(`${BASE}/drafts`, signal),
    refetchInterval: DRAFTS_REFRESH_MS,
  });
}

export function usePlaybooks() {
  return useQuery({
    queryKey: KEYS.playbooks,
    queryFn: ({ signal }) => getJson<Playbook[]>(`${BASE}/playbooks`, signal),
  });
}

export function useVersions(name: string) {
  return useQuery({
    queryKey: KEYS.versions(name),
    queryFn: ({ signal }) => getJson<VersionInfo[]>(`${BASE}/playbooks/${path(name)}/versions`, signal),
  });
}

export function useVersion(name: string, version: number | null) {
  return useQuery({
    queryKey: KEYS.version(name, version ?? 0),
    queryFn: ({ signal }) => getJson<Playbook>(`${BASE}/playbooks/${path(name)}/versions/${version}`, signal),
    enabled: version !== null,
  });
}

export function useMemory(filters: MemoryFilters) {
  return useQuery({
    queryKey: KEYS.memory(filters),
    queryFn: ({ signal }) => getJson<MemoryPage>(memoryQuery(filters), signal),
    placeholderData: (previous) => previous,
  });
}

export function useSettings() {
  return useQuery({
    queryKey: KEYS.settings,
    queryFn: ({ signal }) => getJson<SettingView[]>(`${BASE}/settings`, signal),
  });
}

export function useChanges(area: Area | "") {
  return useQuery({
    queryKey: KEYS.changes(area),
    queryFn: ({ signal }) => getJson<Change[]>(changesQuery(area), signal),
  });
}

// A change, and the queries to read again once the server has accepted it.
function useChange<Input, Output>(send: (input: Input) => Promise<Output>, affects: QueryKey[]) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: send,
    onSuccess: () => Promise.all(affects.map((queryKey) => client.invalidateQueries({ queryKey }))),
  });
}

// Every change is logged, so each one refreshes the change log too.
const LESSONS: QueryKey[] = [KEYS.playbooks, KEYS.allChanges];

export function useApproveDraft() {
  return useChange(
    ({ draftId, body }: { draftId: string; body: { text?: string; playbook?: string } }) =>
      postJson<Approved>(`${BASE}/drafts/${path(draftId)}/approve`, body),
    [KEYS.drafts, ...LESSONS],
  );
}

export function useRejectDraft() {
  return useChange(
    ({ draftId, note }: { draftId: string; note: string }) =>
      postJson<Draft>(`${BASE}/drafts/${path(draftId)}/reject`, note ? { note } : {}),
    [KEYS.drafts, KEYS.allChanges],
  );
}

export function useAddLesson() {
  return useChange(
    ({ playbook, text }: { playbook: string; text: string }) =>
      postJson<Lesson>(`${BASE}/playbooks/${path(playbook)}/lessons`, { text }),
    LESSONS,
  );
}

export function useChangeLesson() {
  return useChange(
    ({ playbook, lessonId, change }: { playbook: string; lessonId: string; change: { text?: string; enabled?: boolean } }) =>
      patchJson<Lesson>(`${BASE}/playbooks/${path(playbook)}/lessons/${path(lessonId)}`, change),
    LESSONS,
  );
}

export function useDeleteLesson() {
  return useChange(
    ({ playbook, lessonId }: { playbook: string; lessonId: string }) =>
      deleteRequest(`${BASE}/playbooks/${path(playbook)}/lessons/${path(lessonId)}`),
    LESSONS,
  );
}

export function useReorder() {
  return useChange(
    ({ playbook, lessonIds }: { playbook: string; lessonIds: string[] }) =>
      putJson<Playbook>(`${BASE}/playbooks/${path(playbook)}/order`, { lesson_ids: lessonIds }),
    LESSONS,
  );
}

export function useRestore() {
  return useChange(
    ({ playbook, version }: { playbook: string; version: number }) =>
      postJson<Playbook>(`${BASE}/playbooks/${path(playbook)}/restore`, { version }),
    LESSONS,
  );
}

// A setting can change a playbook's size limit, so playbooks are read again too.
const SETTINGS: QueryKey[] = [KEYS.settings, KEYS.playbooks, KEYS.allChanges];

export function useSaveSetting() {
  return useChange(
    ({ name, value }: { name: string; value: number }) =>
      putJson<SettingView>(`${BASE}/settings/${path(name)}`, { value }),
    SETTINGS,
  );
}

export function useResetSetting() {
  return useChange(({ name }: { name: string }) => deleteJson<SettingView>(`${BASE}/settings/${path(name)}`), SETTINGS);
}

// --- rules ---

// How many dry-run hits to show for a rule; the total says how many there were.
export const DRY_RUNS_SHOWN = 50;

export function useRules() {
  return useQuery({
    queryKey: KEYS.rules,
    queryFn: ({ signal }) => getJson<RuleSummary[]>(`${BASE}/rules`, signal),
  });
}

export function useRuleVersions(ruleId: string) {
  return useQuery({
    queryKey: KEYS.ruleVersions(ruleId),
    queryFn: ({ signal }) => getJson<RuleVersion[]>(`${BASE}/rules/${path(ruleId)}/versions`, signal),
  });
}

export function useDryRuns(ruleId: string, enabled: boolean) {
  return useQuery({
    queryKey: KEYS.dryRuns(ruleId),
    queryFn: ({ signal }) =>
      getJson<DryRuns>(`${BASE}/rules/${path(ruleId)}/dry-runs?limit=${DRY_RUNS_SHOWN}`, signal),
    enabled,
  });
}

export function useCollected() {
  return useQuery({
    queryKey: KEYS.collected,
    queryFn: ({ signal }) => getJson<Collected>(`${BASE}/collected`, signal),
  });
}

// A rule change can move a setting (a built-in rule's thresholds), add a playbook (a new rule)
// and is always logged.
const RULES: QueryKey[] = [KEYS.rules, KEYS.settings, KEYS.playbooks, KEYS.allChanges];

export function useSetRuleMode() {
  return useChange(
    ({ ruleId, mode }: { ruleId: string; mode: RuleMode }) =>
      postJson<RuleVersion>(`${BASE}/rules/${path(ruleId)}/mode`, { mode }),
    RULES,
  );
}

export function useEditRule() {
  return useChange(
    ({ ruleId, definition }: { ruleId: string; definition: unknown }) =>
      putJson<RuleVersion>(`${BASE}/rules/${path(ruleId)}`, { definition }),
    RULES,
  );
}

export function useRestoreRule() {
  return useChange(
    ({ ruleId, version }: { ruleId: string; version: number }) =>
      postJson<RuleVersion>(`${BASE}/rules/${path(ruleId)}/restore`, { version }),
    RULES,
  );
}

// A backtest changes nothing on the server: its result lives in the mutation that asked.
export function useBacktest() {
  return useMutation({
    mutationFn: (request: BacktestRequest) => postJson<BacktestResult>(`${BASE}/backtest`, request),
  });
}

// --- rule proposals ---

// While a round runs, look at it every 2 s; otherwise now and then (a round can start by itself).
export const ROUND_POLL_MS = 2_000;
const ROUND_IDLE_MS = 30_000;

export function useProposals() {
  return useQuery({
    queryKey: KEYS.proposals,
    queryFn: ({ signal }) => getJson<Proposal[]>(`${BASE}/proposals?limit=200`, signal),
  });
}

export function useRound() {
  return useQuery({
    queryKey: KEYS.round,
    queryFn: ({ signal }) => getJson<RoundView>(`${BASE}/proposals/round`, signal),
    refetchInterval: (query) => (query.state.data?.running ? ROUND_POLL_MS : ROUND_IDLE_MS),
  });
}

export function useSetSchedule() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ trigger, every }: { trigger: TriggerKind; every: number }) =>
      putJson<RoundView>(`${BASE}/proposals/schedule`, { trigger, every }),
    onSuccess: (view) => {
      client.setQueryData(KEYS.round, view);
      return client.invalidateQueries({ queryKey: KEYS.allChanges });
    },
  });
}

export function useRunRound() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => postJson<RoundView>(`${BASE}/proposals/run`),
    // The answer says the round is running, which starts the polling.
    onSuccess: (view) => {
      client.setQueryData(KEYS.round, view);
      return client.invalidateQueries({ queryKey: KEYS.proposals });
    },
  });
}

export type ApproveBody = { definition?: unknown; value?: number; mode?: "live" | "dry_run"; note?: string };

// A decision can add or change a rule, move a setting and add a playbook.
const DECISIONS: QueryKey[] = [KEYS.proposals, ...RULES];

export function useApproveChange() {
  return useChange(
    ({ proposalId, changeId, body }: { proposalId: string; changeId: string; body: ApproveBody }) =>
      postJson<Decided>(`${BASE}/proposals/${path(proposalId)}/changes/${path(changeId)}/approve`, body),
    DECISIONS,
  );
}

export function useRejectChange() {
  return useChange(
    ({ proposalId, changeId, note }: { proposalId: string; changeId: string; note: string }) =>
      postJson<Decided>(
        `${BASE}/proposals/${path(proposalId)}/changes/${path(changeId)}/reject`,
        note ? { note } : {},
      ),
    DECISIONS,
  );
}
