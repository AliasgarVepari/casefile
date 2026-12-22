import { useState } from "react";
import { ApiError, postJson } from "../api";
import {
  clockTime,
  describeAction,
  humanise,
  MODE_LABELS,
  RECORDED_RUN_NOTE,
  RULE_NAMES,
  SEVERITY_LABELS,
  STATUS_LABELS,
} from "../format";
import type { AgentMode, CaseFile, Review, TraceEntry } from "../types";
import { EvidenceList, RawEvent } from "./Evidence";

type Props = {
  file: CaseFile | null;
  agent: AgentMode | null;
  // Why the live model is not investigating, when it is not.
  note: string | null;
  evidence: string | null;
  onEvidence: (eventId: string | null) => void;
  // A case file the server returned after a change made here (a review).
  onCase: (file: CaseFile) => void;
};

function Trace({ trace }: { trace: TraceEntry[] }) {
  const tools = trace.filter((t) => t.kind === "tool").length;
  const tokens = trace.reduce((sum, t) => sum + (t.input_tokens ?? 0) + (t.output_tokens ?? 0), 0);
  const seconds = trace.reduce((sum, t) => sum + t.duration_ms, 0) / 1000;
  return (
    <details className="trace">
      <summary>
        Agent trace: {tools} tool calls, {tokens.toLocaleString("en")} tokens, {seconds.toFixed(1)} s
      </summary>
      <ol>
        {trace.map((entry, index) => (
          <li key={index} className={`trace-${entry.kind}${entry.error ? " trace-error" : ""}`}>
            <span className="mono">{entry.kind === "model" ? "model" : entry.name}</span>
            {entry.kind === "tool" && Object.keys(entry.arguments).length > 0 && (
              <span className="mono muted"> {JSON.stringify(entry.arguments)}</span>
            )}
            <span className="trace-summary">{entry.error ?? entry.summary}</span>
            <span className="mono muted trace-cost">
              {entry.duration_ms} ms
              {entry.input_tokens !== null && ` · ${entry.input_tokens}+${entry.output_tokens ?? 0} tok`}
            </span>
          </li>
        ))}
      </ol>
    </details>
  );
}

function Waiting({ file, agent, note }: { file: CaseFile; agent: AgentMode | null; note: string | null }) {
  const [state, setState] = useState<{ sending: boolean; error: string | null }>({ sending: false, error: null });

  if (file.status === "investigating") return <p className="note">The agent is investigating this flag…</p>;
  if (file.status === "superseded") {
    return <p className="note">A stronger flag on the same accounts replaced this one before it was investigated.</p>;
  }
  if (file.status !== "queued") return null;
  if (agent === "off") {
    return (
      <p className="note">
        The agent is off ({note ?? "no model key is configured"}), so this case waits here and nobody investigates it.
      </p>
    );
  }
  if (agent === "recorded") {
    return (
      <p className="note">
        No recorded investigation fits this flag and the live model is unavailable
        {note ? ` (${note})` : ""}, so it waits here.
      </p>
    );
  }
  if (file.flag.severity !== "low") return <p className="note">Waiting for an investigator…</p>;

  const investigate = () => {
    setState({ sending: true, error: null });
    postJson(`/api/cases/${encodeURIComponent(file.case_id)}/investigate`)
      .then(() => setState({ sending: false, error: null }))
      .catch((error: unknown) =>
        setState({ sending: false, error: error instanceof ApiError ? error.message : "Request failed" }),
      );
  };
  return (
    <div className="note">
      <p>Low-severity flags wait until someone asks for an investigation.</p>
      <button type="button" onClick={investigate} disabled={state.sending}>
        {state.sending ? "Starting…" : "Investigate now"}
      </button>
      {state.error && <p className="error">{state.error}</p>}
    </div>
  );
}

// A person's decision. The agent only recommends: approving is what applies the action.
function Decide({ file, onCase }: { file: CaseFile; onCase: (file: CaseFile) => void }) {
  const [reason, setReason] = useState("");
  const [state, setState] = useState<{ sending: boolean; error: string | null }>({ sending: false, error: null });
  if (file.status !== "awaiting_review" || !file.report) return null;

  const action = file.report.recommended_action;
  const approve = action === "no_action" ? "Approve (no action)" : `Approve: ${humanise(action).toLowerCase()}`;
  const send = (decision: "approve" | "reject") => {
    setState({ sending: true, error: null });
    postJson<CaseFile>(`/api/cases/${encodeURIComponent(file.case_id)}/review`, {
      decision,
      reason: reason.trim() || null,
    })
      .then((updated) => {
        setState({ sending: false, error: null });
        onCase(updated);
      })
      .catch((error: unknown) =>
        setState({ sending: false, error: error instanceof ApiError ? error.message : "Request failed" }),
      );
  };
  return (
    <section className="decide" aria-labelledby="decide-title">
      <h3 id="decide-title">Your decision</h3>
      <label htmlFor="review-reason">Reason (needed to reject)</label>
      <textarea
        id="review-reason"
        rows={2}
        maxLength={500}
        value={reason}
        onChange={(event) => setReason(event.target.value)}
      />
      <div className="decide-buttons">
        <button type="button" className="primary" disabled={state.sending} onClick={() => send("approve")}>
          {approve}
        </button>
        <button
          type="button"
          className="ghost"
          disabled={state.sending || !reason.trim()}
          title={reason.trim() ? undefined : "Say why first: a lesson is drafted from your reason"}
          onClick={() => send("reject")}
        >
          Reject
        </button>
      </div>
      <p className="muted small">
        Approving acts on the simulated accounts only. Rejecting applies nothing, and the AI drafts a lesson
        from your reason for a person to approve in the console.
      </p>
      {state.error && (
        <p className="error" role="alert">
          {state.error}
        </p>
      )}
    </section>
  );
}

function Decision({ review }: { review: Review }) {
  const when = `${clockTime(review.reviewed_at)} UTC`;
  return (
    <section className={`decision decision-${review.decision}`} aria-labelledby="decision-title">
      <h3 id="decision-title">Decision</h3>
      {review.decision === "approve" ? (
        <>
          <p>Approved at {when}. Simulated actions applied:</p>
          {review.actions.length > 0 ? (
            <ul>
              {review.actions.map((action, index) => (
                <li key={index}>{describeAction(action)}</li>
              ))}
            </ul>
          ) : (
            <p className="muted">None: the recommendation was no action.</p>
          )}
        </>
      ) : (
        <p>Rejected at {when}: nothing was applied.</p>
      )}
      {review.reason && <blockquote>{review.reason}</blockquote>}
    </section>
  );
}

export function CaseDetail({ file, agent, note, evidence, onEvidence, onCase }: Props) {
  if (!file) {
    return (
      <section className="panel detail" aria-labelledby="detail-title">
        <h2 id="detail-title">Case file</h2>
        <p className="empty">Select a case to read its file.</p>
      </section>
    );
  }
  const { flag, report } = file;
  const select = (id: string) => onEvidence(id === evidence ? null : id);

  return (
    <section className="panel detail" aria-labelledby="detail-title">
      <div className="panel-head">
        <h2 id="detail-title">
          {flag.rule_id} {RULE_NAMES[flag.rule_id]}
        </h2>
        <span className={`status status-${file.status}`}>{STATUS_LABELS[file.status]}</span>
      </div>
      <p className="meta muted">
        <span className={`severity severity-${flag.severity}`}>{SEVERITY_LABELS[flag.severity]}</span>{" "}
        <span className="mono">{file.case_id}</span> · flagged {clockTime(flag.created_at)} UTC ·{" "}
        <span className="mono">{flag.account_ids.join(", ")}</span>
        {file.mode && (
          <>
            {" · "}
            <span
              className={`mode mode-${file.mode}`}
              data-testid="case-mode"
              title={file.mode === "recorded" ? RECORDED_RUN_NOTE : undefined}
            >
              {MODE_LABELS[file.mode]}
              {file.mode === "live" && file.model ? ` · ${file.model}` : ""}
            </span>
          </>
        )}
      </p>

      <h3>Why it was flagged</h3>
      <p>{flag.reason}</p>
      <p className="evidence-line">
        Triggering events: <EvidenceList ids={flag.triggering_event_ids} selected={evidence} onSelect={select} />
      </p>

      {file.mode === "recorded" && <p className="muted small">{RECORDED_RUN_NOTE}</p>}

      <Waiting key={file.case_id} file={file} agent={agent} note={note} />

      {file.errors.length > 0 && (
        <div className="problem">
          <h3>{file.status === "rate_limited" ? "The model provider refused" : "Needs a person"}</h3>
          <ul>
            {file.errors.map((error, index) => (
              <li key={index}>{error}</li>
            ))}
          </ul>
          {!report && <p className="muted">No case file was accepted; the flag above is the raw evidence.</p>}
        </div>
      )}

      {report && (
        <>
          <h3>Summary</h3>
          <p>{report.summary}</p>
          <dl className="assessment">
            <div>
              <dt>Typology</dt>
              <dd>{humanise(report.typology)}</dd>
            </div>
            <div>
              <dt>Confidence</dt>
              <dd className="mono">{Math.round(report.confidence * 100)}%</dd>
            </div>
            <div>
              <dt>Recommended action</dt>
              <dd>{humanise(report.recommended_action)}</dd>
            </div>
          </dl>
          <p className="muted small">The agent only recommends. Nothing happens to an account until a person approves.</p>
          {file.review ? <Decision review={file.review} /> : <Decide key={file.case_id} file={file} onCase={onCase} />}

          <h3>Findings</h3>
          <ul className="findings">
            {report.findings.map((finding, index) => (
              <li key={index}>
                <p>{finding.claim}</p>
                <EvidenceList ids={finding.evidence_event_ids} selected={evidence} onSelect={select} />
              </li>
            ))}
          </ul>

          <h3>Timeline</h3>
          <ol className="timeline">
            {report.timeline.map((entry, index) => (
              <li key={index}>
                <time className="mono muted" dateTime={entry.time}>
                  {clockTime(entry.time)}
                </time>
                <span>{entry.description}</span>
                <EvidenceList ids={entry.event_ids} selected={evidence} onSelect={select} />
              </li>
            ))}
          </ol>

          <h3>Innocent explanation</h3>
          <p>{report.innocent_explanation}</p>
        </>
      )}

      {evidence && <RawEvent eventId={evidence} onClose={() => onEvidence(null)} />}
      {file.trace.length > 0 && <Trace trace={file.trace} />}
    </section>
  );
}
