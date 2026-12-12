import { useState } from "react";
import { ApiError, postJson } from "../api";
import { clockTime, humanise, MODE_LABELS, RULE_NAMES, SEVERITY_LABELS, STATUS_LABELS } from "../format";
import type { AgentMode, CaseFile, TraceEntry } from "../types";
import { EvidenceList, RawEvent } from "./Evidence";

type Props = {
  file: CaseFile | null;
  agent: AgentMode | null;
  evidence: string | null;
  onEvidence: (eventId: string | null) => void;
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

function Waiting({ file, agent }: { file: CaseFile; agent: AgentMode | null }) {
  const [state, setState] = useState<{ sending: boolean; error: string | null }>({ sending: false, error: null });

  if (file.status === "investigating") return <p className="note">The agent is investigating this flag…</p>;
  if (file.status === "superseded") {
    return <p className="note">A stronger flag on the same accounts replaced this one before it was investigated.</p>;
  }
  if (file.status !== "queued") return null;
  if (agent === "off") {
    return (
      <p className="note">
        The agent is off: no model key is configured, so this case waits here and nobody investigates it.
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

export function CaseDetail({ file, agent, evidence, onEvidence }: Props) {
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
            <span className={`mode mode-${file.mode}`} data-testid="case-mode">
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

      <Waiting key={file.case_id} file={file} agent={agent} />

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
