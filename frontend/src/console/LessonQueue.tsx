import { useState } from "react";
import { humanise, RULE_NAMES, SEVERITY_LABELS } from "../format";
import { DRAFT_ORDER, DRAFT_STATUS_LABELS, LESSON_MAX_CHARS, PLAYBOOK_TITLES, when } from "./format";
import { errorText, useApproveDraft, useDrafts, useRejectDraft } from "./queries";
import { useConsole } from "./store";
import type { Draft, DraftCase } from "./types";

function sorted(drafts: Draft[]): Draft[] {
  return [...drafts].sort((a, b) => {
    const order = DRAFT_ORDER[a.status] - DRAFT_ORDER[b.status];
    if (order !== 0) return order;
    const at = (d: Draft) => d.decided_at ?? d.created_at;
    return at(a) < at(b) ? 1 : at(a) > at(b) ? -1 : 0;
  });
}

function ruleName(ruleId: string): string {
  return `${ruleId} ${RULE_NAMES[ruleId] ?? ""}`.trim();
}

function DraftList({ drafts, selected }: { drafts: Draft[]; selected: string | null }) {
  const select = useConsole((state) => state.selectDraft);
  const open = drafts.filter((d) => d.status === "waiting" || d.status === "needs_writing").length;
  return (
    <section className="panel" aria-labelledby="drafts-title">
      <div className="panel-head">
        <h2 id="drafts-title">Lesson drafts</h2>
        <span className="muted small">{open} need a person</span>
      </div>
      {drafts.length === 0 ? (
        <p className="empty">
          No drafts yet. When a reviewer rejects a case file, the AI drafts a lesson from their reason and it waits
          here.
        </p>
      ) : (
        <ul className="case-list">
          {drafts.map((draft) => (
            <li key={draft.draft_id}>
              <button
                type="button"
                className={`case-row draft-row${draft.draft_id === selected ? " selected" : ""}`}
                aria-current={draft.draft_id === selected ? "true" : undefined}
                onClick={() => select(draft.draft_id)}
              >
                <span className="mono">{draft.rule_id}</span>
                <span className="case-main">
                  <span className="draft-text">{draft.text ?? draft.problem ?? "No text"}</span>
                  <span className="mono muted small">{draft.case_id}</span>
                </span>
                <span className={`status draft-${draft.status}`}>{DRAFT_STATUS_LABELS[draft.status]}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

// The case behind the draft, kept with it: what the AI was shown, or would have been.
function CaseEvidence({ snapshot, drafted }: { snapshot: DraftCase; drafted: boolean }) {
  const { flag, case_file: report } = snapshot;
  const playbooks = Object.entries(snapshot.playbooks);
  return (
    <section className="draft-evidence" aria-labelledby="evidence-title">
      <h3 id="evidence-title">{drafted ? "What the AI was shown" : "The case behind this draft"}</h3>

      <h4>The flag</h4>
      <p>
        <span className={`severity severity-${flag.severity}`}>{SEVERITY_LABELS[flag.severity]}</span>{" "}
        {ruleName(flag.rule_id)} · <span className="mono">{flag.flag_id}</span>
      </p>
      <p>
        <span className="muted small">Reason, written by the rule's code: </span>
        {flag.reason}
      </p>
      <h4>Accounts</h4>
      <ul className="plain-list">
        {flag.account_ids.map((id) => {
          const account = snapshot.accounts.find((a) => a.account_id === id);
          return (
            <li key={id}>
              <span className="mono">{id}</span>
              {account && <span className="muted"> · {account.display_name}</span>}
            </li>
          );
        })}
      </ul>

      <h4>The case file</h4>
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
      <h5>Findings</h5>
      <ul className="findings">
        {report.findings.map((finding, index) => (
          <li key={index}>
            <p>{finding.claim}</p>
            <span className="mono muted small">{finding.evidence_event_ids.join(", ")}</span>
          </li>
        ))}
      </ul>
      <h5>Timeline</h5>
      <ol className="timeline">
        {report.timeline.map((entry, index) => (
          <li key={index}>
            <time className="mono muted" dateTime={entry.time}>
              {when(entry.time)}
            </time>
            <span>{entry.description}</span>
            <span className="mono muted small">{entry.event_ids.join(", ")}</span>
          </li>
        ))}
      </ol>
      <h5>Innocent explanation</h5>
      <p>{report.innocent_explanation}</p>
      <p className="muted small">
        Investigated by {snapshot.model ?? "an unknown model"}
        {playbooks.length > 0
          ? ` with playbooks ${playbooks.map(([name, version]) => `${name} v${version}`).join(", ")}`
          : " with no playbooks"}
        .
      </p>

      <h4>Investigation steps</h4>
      {snapshot.steps.length === 0 ? (
        <p className="muted">No steps were kept.</p>
      ) : (
        <ol className="steps">
          {snapshot.steps.map((step, index) => (
            <li key={index} className={`trace-${step.kind}${step.error ? " trace-error" : ""}`}>
              <span className="mono">{step.kind === "model" ? "model" : step.name}</span>
              {step.kind === "tool" && Object.keys(step.arguments).length > 0 && (
                <span className="mono muted"> {JSON.stringify(step.arguments)}</span>
              )}
              <span className="trace-summary">{step.error ?? step.summary}</span>
            </li>
          ))}
        </ol>
      )}

      <h4>Cited events</h4>
      {snapshot.cited_events.length === 0 ? (
        <p className="muted">None.</p>
      ) : (
        <div className="table-wrap">
          <table className="console-table">
            <thead>
              <tr>
                <th scope="col">Event</th>
                <th scope="col">Type</th>
                <th scope="col">Time</th>
                <th scope="col">Account</th>
                <th scope="col">Payload</th>
              </tr>
            </thead>
            <tbody>
              {snapshot.cited_events.map((event) => (
                <tr key={event.event_id}>
                  <td className="mono">{event.event_id}</td>
                  <td>{humanise(event.type)}</td>
                  <td className="mono">{when(event.occurred_at)}</td>
                  <td className="mono">{event.account_id}</td>
                  <td>
                    <pre className="mono payload">{JSON.stringify(event.payload, null, 2)}</pre>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <h4>The reviewer's decision</h4>
      <p>
        {snapshot.review.decision === "reject" ? "Rejected" : "Approved"} at {when(snapshot.review.reviewed_at)}
      </p>
      {snapshot.review.reason ? (
        <blockquote className="reason">{snapshot.review.reason}</blockquote>
      ) : (
        <p className="muted">No reason given.</p>
      )}
    </section>
  );
}

// A person decides: approve the AI's text as is, edit it, write it when there is none, or reject.
function Decide({ draft }: { draft: Draft }) {
  const stored = useConsole((state) => state.draftEdits[draft.draft_id]);
  const editDraft = useConsole((state) => state.editDraft);
  const edit = stored ?? { text: draft.text ?? "", playbook: draft.playbook };
  const [note, setNote] = useState("");
  const approve = useApproveDraft();
  const reject = useRejectDraft();
  const busy = approve.isPending || reject.isPending;

  const writing = draft.text === null;
  const edited = !writing && edit.text.trim() !== draft.text;
  const moved = edit.playbook !== draft.playbook;
  const choices = [draft.rule_id, "general"].filter((name, index, all) => name in PLAYBOOK_TITLES && all.indexOf(name) === index);
  if (!choices.includes(draft.playbook)) choices.unshift(draft.playbook);
  const id = draft.draft_id;

  const onApprove = () => {
    const body: { text?: string; playbook?: string } = {};
    if (writing || edited) body.text = edit.text.trim();
    if (moved) body.playbook = edit.playbook;
    reject.reset();
    approve.mutate({ draftId: id, body }, { onSuccess: () => editDraft(id, null) });
  };
  const onReject = () => {
    approve.reset();
    reject.mutate({ draftId: id, note: note.trim() }, { onSuccess: () => editDraft(id, null) });
  };

  const label = writing ? "Save as a lesson" : edited ? "Approve edited lesson" : "Approve as drafted";
  const error = approve.error ?? reject.error;
  return (
    <section className="decide" aria-labelledby="decide-draft-title">
      <h3 id="decide-draft-title">{writing ? "Write the lesson" : "Your decision"}</h3>
      {writing && (
        <p className="muted small">
          There is no usable AI draft. Read the case below and write the lesson yourself, or reject the draft.
        </p>
      )}
      <label htmlFor={`draft-text-${id}`}>Lesson text</label>
      <textarea
        id={`draft-text-${id}`}
        rows={3}
        value={edit.text}
        aria-describedby={`draft-count-${id}`}
        onChange={(event) => editDraft(id, { ...edit, text: event.target.value })}
      />
      <p id={`draft-count-${id}`} className={`muted small${edit.text.trim().length > LESSON_MAX_CHARS ? " error" : ""}`}>
        {edit.text.trim().length} of {LESSON_MAX_CHARS} characters. A lesson is about the pattern: code refuses IDs,
        addresses and names from the case.
      </p>
      <label htmlFor={`draft-playbook-${id}`}>Playbook</label>
      <select
        id={`draft-playbook-${id}`}
        value={edit.playbook}
        onChange={(event) => editDraft(id, { ...edit, playbook: event.target.value })}
      >
        {choices.map((name) => (
          <option key={name} value={name}>
            {PLAYBOOK_TITLES[name] ?? name}
          </option>
        ))}
      </select>
      <div className="decide-buttons">
        <button type="button" className="primary" disabled={busy || !edit.text.trim()} onClick={onApprove}>
          {label}
        </button>
        {(edited || moved) && (
          <button type="button" className="ghost" disabled={busy} onClick={() => editDraft(id, null)}>
            Undo my edits
          </button>
        )}
      </div>
      <label htmlFor={`draft-note-${id}`}>Note on rejecting (optional)</label>
      <input
        id={`draft-note-${id}`}
        type="text"
        maxLength={500}
        value={note}
        onChange={(event) => setNote(event.target.value)}
      />
      <div className="decide-buttons">
        <button type="button" className="ghost" disabled={busy} onClick={onReject}>
          Reject draft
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

function Decided({ draft }: { draft: Draft }) {
  return (
    <section className={`decision decision-${draft.status === "approved" ? "approve" : "reject"}`}>
      <h3>{draft.status === "approved" ? "Approved" : "Rejected"}</h3>
      <p>
        {draft.status === "approved" ? "Approved" : "Rejected"} at {when(draft.decided_at)}
        {draft.status === "approved" && draft.lesson_id && (
          <>
            {" "}
            as lesson <span className="mono">{draft.lesson_id}</span>
          </>
        )}
        .
      </p>
      {draft.note && <blockquote>{draft.note}</blockquote>}
    </section>
  );
}

function DraftDetail({ draft }: { draft: Draft | null }) {
  if (!draft) {
    return (
      <section className="panel" aria-labelledby="draft-title">
        <h2 id="draft-title">Draft</h2>
        <p className="empty">Select a draft to read it and everything the AI used to write it.</p>
      </section>
    );
  }
  const open = draft.status === "waiting" || draft.status === "needs_writing";
  const tokens =
    draft.input_tokens !== null || draft.output_tokens !== null
      ? ` · ${draft.input_tokens ?? 0} in, ${draft.output_tokens ?? 0} out tokens`
      : "";
  return (
    <section className="panel" aria-labelledby="draft-title">
      <div className="panel-head">
        <h2 id="draft-title">Lesson draft for case {draft.case_id}</h2>
        <span className={`status draft-${draft.status}`}>{DRAFT_STATUS_LABELS[draft.status]}</span>
      </div>
      <p className="meta muted">
        {ruleName(draft.rule_id)} · for playbook {PLAYBOOK_TITLES[draft.playbook] ?? draft.playbook} · drafted{" "}
        {when(draft.created_at)} · {draft.model ? `by ${draft.model}${tokens}` : "no model wrote it"}
      </p>

      <h3>The AI's lesson</h3>
      {draft.text ? <blockquote className="lesson-quote">{draft.text}</blockquote> : <p className="muted">No text.</p>}
      {draft.problem && (
        <div className="problem">
          <p>{draft.problem}</p>
        </div>
      )}

      {open ? <Decide key={draft.draft_id} draft={draft} /> : <Decided draft={draft} />}
      <CaseEvidence snapshot={draft.case} drafted={draft.model !== null} />
    </section>
  );
}

export function LessonQueue() {
  const drafts = useDrafts();
  const selected = useConsole((state) => state.draft);
  if (drafts.isPending) return <p className="empty console-loading">Loading drafts…</p>;
  if (drafts.isError) {
    return (
      <p className="error console-loading" role="alert">
        Could not load the drafts: {errorText(drafts.error)}
      </p>
    );
  }
  const list = sorted(drafts.data);
  const shown = list.find((d) => d.draft_id === selected) ?? null;
  return (
    <div className="console-split">
      <DraftList drafts={list} selected={selected} />
      <DraftDetail draft={shown} />
    </div>
  );
}
