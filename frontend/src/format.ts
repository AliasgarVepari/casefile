// Wording and formatting used across the page. Labels that must stay honest (price source,
// how a case file was produced) live here so tests can pin them.
import type {
  AgentMode,
  AppliedAction,
  CaseMode,
  CaseStatus,
  PlatformEvent,
  PriceSource,
  Severity,
  Tick,
  WorldStatus,
} from "./types";

export const PRICE_LABELS: Record<PriceSource | "none", string> = {
  live: "Live prices",
  simulated: "Simulated prices",
  none: "Waiting for prices",
};

// How a case file was produced. A replayed investigation must always read "Recorded run".
export const MODE_LABELS: Record<CaseMode, string> = {
  live: "Live run",
  recorded: "Recorded run",
  scripted: "Scripted run (test model)",
};

export const AGENT_LABELS: Record<AgentMode, string> = {
  live: "Agent on",
  recorded: "Agent: recorded runs",
  scripted: "Agent: scripted test model",
  off: "Agent off",
};

// Who is paying for live investigations must be plain: the site, a visitor, or this visitor.
export function agentLabel(status: WorldStatus): string {
  const label = AGENT_LABELS[status.agent];
  if (!status.on_visitor_key || status.agent === "recorded" || status.agent === "off") return label;
  return status.your_key?.active ? `${label}: your key` : `${label}: a visitor's key`;
}

// What replay mode means, shown wherever a recorded run appears.
export const RECORDED_RUN_NOTE =
  "Scenarios and investigations were recorded with the real model, then replayed here with new IDs and times. Market prices are not replayed.";

export const STATUS_LABELS: Record<CaseStatus, string> = {
  queued: "Queued",
  investigating: "Investigating",
  awaiting_review: "Awaiting review",
  needs_manual: "Needs manual review",
  rate_limited: "Rate limited",
  superseded: "Superseded",
  approved: "Approved",
  rejected: "Rejected",
};

// What an approved case file did to the simulated accounts.
export function describeAction(action: AppliedAction): string {
  switch (action.kind) {
    case "hold_withdrawal":
      return `Withdrawal ${action.event_id ?? "?"} held`;
    case "restrict_account":
      return `${action.account_id} restricted`;
    case "request_documents":
      return `Documents requested from ${action.account_id}`;
    case "monitor":
      return `${action.account_id} added to monitoring`;
    case "escalate":
      return `${action.account_id} escalated`;
    case "no_action":
      return "Nothing to apply";
  }
}

// Large numbers, shortened: 950, 8.3K, 1.2M.
export function compact(value: number): string {
  return new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(value);
}

export const SEVERITY_LABELS: Record<Severity, string> = {
  high: "High",
  medium: "Medium",
  low: "Low",
};

export const RULE_NAMES: Record<string, string> = {
  R1: "Low-trade cash-out",
  R2: "Linked new accounts",
  R3: "Mirror trading",
  R4: "Card testing",
  R5: "Account takeover",
};

// The name to show after a rule's ID. R1 to R5 are code; N1, N2 and on are rules a person
// approved from an AI proposal, whose names live in the console, not in the flag.
export const APPROVED_RULE = "Approved rule";

export function ruleName(ruleId: string): string {
  return RULE_NAMES[ruleId] ?? (/^N\d+$/.test(ruleId) ? APPROVED_RULE : "Rule");
}

export function humanise(value: string): string {
  const text = value.replaceAll("_", " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function clockTime(iso: string): string {
  return iso.slice(11, 19);
}

export function money(value: unknown): string {
  return typeof value === "number" ? value.toFixed(2) : "?";
}

export function quote(tick: Tick): string {
  return tick.quote.toFixed(tick.pip_size);
}

// One short line per event for the feed. Never includes free text such as display names.
export function describe(event: PlatformEvent): string {
  const p = event.payload;
  switch (event.type) {
    case "account_opened":
      return `opened an account · ${String(p.country)}`;
    case "login":
      return `logged in · ${String(p.country)} · ${String(p.device_fp)}`;
    case "credentials_changed":
      return `changed ${String(p.changed).replaceAll("_", " ")}`;
    case "deposit_attempt":
      return `deposit ${money(p.amount)} by ${String(p.method).replaceAll("_", " ")} · ${String(p.status)}`;
    case "bonus_credited":
      return `bonus ${money(p.amount)}`;
    case "trade_opened":
      return `${String(p.direction)} ${String(p.symbol)} · stake ${money(p.stake)}`;
    case "trade_settled":
      return `settled ${String(p.symbol)} · payout ${money(p.payout)}`;
    case "withdrawal_requested":
      return `withdrawal ${money(p.amount)} to ${String(p.method).replaceAll("_", " ")}`;
    default:
      return humanise(event.type);
  }
}
