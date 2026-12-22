import { useState } from "react";
import { ruleName } from "../format";
import { BacktestView } from "./Backtest";
import { DefinitionEditor, DefinitionView } from "./Definition";
import { g } from "./describe";
import { asJson, CHANGE_KIND_LABELS, CHANGE_STATUS_LABELS, parseJson, when } from "./format";
import { errorText, useApproveChange, useBacktest, useRejectChange, type ApproveBody } from "./queries";
import { changeKey, useConsole, type ChangeEdit } from "./store";
import type { BacktestRequest, Proposal, ProposedChange, RuleSummary } from "./types";

// What the change is about, in one line.
function target(change: ProposedChange, rules: Map<string, RuleSummary>): string {
  const named = (ruleId: string | null) => {
    if (!ruleId) return "an unknown rule";
    return `${ruleId} ${rules.get(ruleId)?.name ?? ruleName(ruleId)}`;
  };
  switch (change.kind) {
    case "new_rule":
      return `New rule "${change.definition?.name ?? "unnamed"}"${change.rule_id ? `, added as ${change.rule_id}` : ""}`;
    case "edit_rule":
      return `${named(change.rule_id)}: a new definition`;
    case "threshold":
      return `${named(change.rule_id)} · ${change.setting ?? "?"}: ${change.current === null ? "?" : g(change.current)} → ${change.value === null ? "?" : g(change.value)}`;
    case "switch_off":
      return `${named(change.rule_id)}: switch off`;
  }
}

// The text a person edits: the definition as JSON, or the threshold's value.
function originalText(change: ProposedChange): string {
  if (change.kind === "threshold") return change.value === null ? "" : g(change.value);
  if (change.kind === "new_rule" || change.kind === "edit_rule") return asJson(change.definition);
  return "";
}

type Edited = { ok: true; edited: boolean; definition?: unknown; value?: number } | { ok: false; error: string };

// The person's edit, read: what to send, and whether it differs from the AI's.
function readEdit(change: ProposedChange, text: string): Edited {
  if (change.kind === "threshold") {
    const value = Number(text);
    if (text.trim() === "" || !Number.isFinite(value)) return { ok: false, error: "The value must be a number." };
    return { ok: true, edited: value !== change.value, value };
  }
  if (change.kind === "new_rule" || change.kind === "edit_rule") {
    const parsed = parseJson(text);
    if (!parsed.ok) return parsed;
    const edited = JSON.stringify(parsed.value) !== JSON.stringify(change.definition);
    return { ok: true, edited, definition: parsed.value };
  }
  return { ok: true, edited: false };
}

function Decide({ proposal, change }: { proposal: Proposal; change: ProposedChange }) {
  const key = changeKey(proposal.proposal_id, change.change_id);
  const original = originalText(change);
  const stored = useConsole((state) => state.changeEdits[key]);
  const editChange = useConsole((state) => state.editChange);
  const edit: ChangeEdit = stored ?? { text: original, mode: "dry_run", note: "" };
  const [editing, setEditing] = useState(stored !== undefined && stored.text !== original);
  const approve = useApproveChange();
  const reject = useRejectChange();
  const backtest = useBacktest();
  const busy = approve.isPending || reject.isPending;
  const read = readEdit(change, edit.text);
  const edited = read.ok && read.edited;
  const editable = change.kind !== "switch_off";
  const id = `${proposal.proposal_id}-${change.change_id}`;
  const set = (part: Partial<ChangeEdit>) => editChange(key, { ...edit, ...part });

  const onBacktest = () => {
    if (!read.ok) return;
    const request: BacktestRequest = { kind: change.kind, rule_id: change.rule_id };
    if (change.kind === "new_rule" || change.kind === "edit_rule") request.definition = read.definition;
    if (change.kind === "threshold") {
      request.setting = change.setting;
      request.value = read.value ?? null;
    }
    backtest.mutate(request);
  };
  const onApprove = () => {
    if (!read.ok) return;
    const body: ApproveBody = {};
    if (change.kind === "new_rule") body.mode = edit.mode;
    if (read.edited && read.definition !== undefined) body.definition = read.definition;
    if (read.edited && read.value !== undefined) body.value = read.value;
    if (edit.note.trim()) body.note = edit.note.trim();
    reject.reset();
    approve.mutate(
      { proposalId: proposal.proposal_id, changeId: change.change_id, body },
      { onSuccess: () => editChange(key, null) },
    );
  };
  const onReject = () => {
    approve.reset();
    reject.mutate(
      { proposalId: proposal.proposal_id, changeId: change.change_id, note: edit.note.trim() },
      { onSuccess: () => editChange(key, null) },
    );
  };

  const error = approve.error ?? reject.error;
  const approveLabel =
    change.kind === "new_rule"
      ? `Approve${edited ? " edited rule" : ""}: start ${edit.mode === "live" ? "live" : "in dry run"}`
      : edited
        ? "Approve edited change"
        : "Approve";
  return (
    <section className="decide" aria-label={`Decide on change ${change.change_id}`}>
      <h4>Your decision</h4>
      {change.kind === "new_rule" && (
        <fieldset className="mode-choice">
          <legend>The new rule starts</legend>
          <label>
            <input
              type="radio"
              name={`${id}-mode`}
              value="dry_run"
              checked={edit.mode === "dry_run"}
              onChange={() => set({ mode: "dry_run" })}
            />
            In dry run: records what it would flag, raises no flag
          </label>
          <label>
            <input
              type="radio"
              name={`${id}-mode`}
              value="live"
              checked={edit.mode === "live"}
              onChange={() => set({ mode: "live" })}
            />
            Live: raises flags the investigator picks up
          </label>
        </fieldset>
      )}
      {editable && !editing && (
        <div className="decide-buttons">
          <button type="button" className="ghost" onClick={() => setEditing(true)}>
            Edit before approving
          </button>
        </div>
      )}
      {editable && editing && change.kind === "threshold" && (
        <>
          <label htmlFor={`${id}-value`}>New value for {change.setting}</label>
          <input
            id={`${id}-value`}
            type="number"
            step="any"
            value={edit.text}
            onChange={(event) => set({ text: event.target.value })}
          />
        </>
      )}
      {editable && editing && change.kind !== "threshold" && (
        <DefinitionEditor
          id={`${id}-definition`}
          label="Definition to approve"
          text={edit.text}
          onChange={(text) => set({ text })}
        />
      )}
      {!read.ok && editing && change.kind === "threshold" && <p className="error small">{read.error}</p>}
      <div className="decide-buttons">
        <button type="button" className="ghost" disabled={!read.ok || backtest.isPending} onClick={onBacktest}>
          {backtest.isPending ? "Backtesting…" : edited ? "Backtest my edit" : "Backtest again"}
        </button>
        {editing && (
          <button
            type="button"
            className="ghost"
            disabled={busy}
            onClick={() => {
              editChange(key, edit.note || edit.mode !== "dry_run" ? { ...edit, text: original } : null);
              setEditing(false);
              backtest.reset();
            }}
          >
            Undo my edits
          </button>
        )}
      </div>
      {backtest.error && (
        <p className="error" role="alert">
          {errorText(backtest.error)}
        </p>
      )}
      {backtest.data && (
        <BacktestView result={backtest.data} title={edited ? "Backtest of your edit" : "Backtest again, on the data now"} />
      )}
      <label htmlFor={`${id}-note`}>Note (optional)</label>
      <input
        id={`${id}-note`}
        type="text"
        maxLength={500}
        value={edit.note}
        onChange={(event) => set({ note: event.target.value })}
      />
      <div className="decide-buttons">
        <button type="button" className="primary" disabled={busy || !read.ok} onClick={onApprove}>
          {approveLabel}
        </button>
        <button type="button" className="ghost" disabled={busy} onClick={onReject}>
          Reject change
        </button>
      </div>
      {error && (
        <p className="error" role="alert">
          {errorText(error)}
        </p>
      )}
    </section>
  );
}

type CardProps = {
  proposal: Proposal;
  change: ProposedChange;
  rules: Map<string, RuleSummary>;
  onOpen: (proposalId: string) => void;
};

export function ChangeCard({ proposal, change, rules, onOpen }: CardProps) {
  const refused = change.problem !== null;
  const open = change.status === "waiting" && !refused && proposal.status !== "merged";
  const status = refused && change.status === "waiting" ? "Refused by code" : CHANGE_STATUS_LABELS[change.status];
  const current = change.kind === "edit_rule" && change.rule_id ? rules.get(change.rule_id) : undefined;
  return (
    <li className={`proposed-change change-${change.status}${refused ? " change-refused" : ""}`}>
      <div className="change-head">
        <span className="mono">{change.change_id}</span>
        <span className="pill">{CHANGE_KIND_LABELS[change.kind]}</span>
        <span className={`status change-status-${refused ? "refused" : change.status}`}>{status}</span>
        {change.edited && <span className="pill overridden">Edited by a person</span>}
      </div>
      <p className="change-target">{target(change, rules)}</p>

      {change.reasoning && (
        <div className="ai-written">
          <h5>The AI's reasoning</h5>
          <p className="muted small">Written by the AI. It is not a statistic: the backtest below is counted by code.</p>
          <blockquote className="reason">{change.reasoning}</blockquote>
        </div>
      )}

      {change.definition && (
        <>
          <h5>{change.kind === "edit_rule" ? "The proposed definition" : "The rule"}</h5>
          <DefinitionView definition={change.definition} />
          {current && (
            <>
              <h5>{current.rule_id} as it is now</h5>
              <pre className="rule-words">{current.text}</pre>
            </>
          )}
        </>
      )}

      {change.carries.length > 0 && (
        <p className="small">
          Carries on:{" "}
          {change.carries.map((carried, index) => {
            const proposalId = carried.split("/")[0] ?? carried;
            return (
              <span key={carried}>
                {index > 0 && ", "}
                <button type="button" className="link-button mono" onClick={() => onOpen(proposalId)}>
                  {carried}
                </button>
              </span>
            );
          })}
        </p>
      )}

      {refused && (
        <div className="problem" role="note">
          <p>
            <strong>Refused by code's checks:</strong> {change.problem}
          </p>
          <p className="small">This change cannot be approved as it stands.</p>
        </div>
      )}

      {change.backtest ? (
        <BacktestView result={change.backtest} />
      ) : (
        <p className="muted small">No backtest: code could not run this change.</p>
      )}

      {change.status !== "waiting" && change.status !== "merged" && (
        <div className={`decision decision-${change.status === "approved" ? "approve" : "reject"}`}>
          <p>
            {CHANGE_STATUS_LABELS[change.status]} at {when(change.decided_at)}
            {change.edited ? ", edited by a person" : ""}.
          </p>
          {change.applied && <p>What approving did: {change.applied}.</p>}
          {change.note && <blockquote>{change.note}</blockquote>}
        </div>
      )}
      {change.status === "merged" && <p className="muted small">Merged into a later proposal: decide there.</p>}

      {open && <Decide key={`${proposal.proposal_id}-${change.change_id}`} proposal={proposal} change={change} />}
    </li>
  );
}
