import { Fragment, useState, type FormEvent } from "react";
import { humanise, RULE_NAMES, SEVERITY_LABELS } from "../format";
import { when } from "./format";
import { errorText, useMemory, useRules } from "./queries";
import { MEMORY_PAGE, useConsole, type MemoryFilters } from "./store";
import type { MemoryRecord } from "./types";

const DECISIONS: { value: MemoryFilters["decision"]; label: string }[] = [
  { value: "", label: "Any" },
  { value: "approve", label: "Approved" },
  { value: "reject", label: "Rejected" },
  { value: "none", label: "Undecided" },
];

const REVIEWERS: { value: MemoryFilters["reviewer"]; label: string }[] = [
  { value: "", label: "Anyone" },
  { value: "person", label: "A person" },
  { value: "simulated", label: "Simulated reviewer" },
];

// Who decided. The simulated reviewer is never passed off as a person.
function reviewerLabel(record: MemoryRecord): string {
  if (record.reviewer === "simulated") return "simulated reviewer";
  if (record.reviewer === "person") return "a person";
  return "–";
}

function decisionLabel(record: MemoryRecord): string {
  if (record.decision === "approve") return "Approved";
  if (record.decision === "reject") return "Rejected";
  return "Undecided";
}

function Filters() {
  const filters = useConsole((state) => state.memory);
  const filter = useConsole((state) => state.filterMemory);
  const [text, setText] = useState(filters.q);
  // Every rule, approved ones included; R1 to R5 until the list arrives.
  const rules = useRules().data?.map((rule) => [rule.rule_id, rule.name] as const) ?? Object.entries(RULE_NAMES);
  const search = (event: FormEvent) => {
    event.preventDefault();
    filter({ q: text });
  };
  return (
    <form className="filters" role="search" aria-label="Filter past cases" onSubmit={search}>
      <label>
        Rule
        <select value={filters.rule} onChange={(event) => filter({ rule: event.target.value })}>
          <option value="">All rules</option>
          {rules.map(([id, name]) => (
            <option key={id} value={id}>
              {id} {name}
            </option>
          ))}
        </select>
      </label>
      <label>
        Decision
        <select
          value={filters.decision}
          onChange={(event) => filter({ decision: event.target.value as MemoryFilters["decision"] })}
        >
          {DECISIONS.map((d) => (
            <option key={d.value} value={d.value}>
              {d.label}
            </option>
          ))}
        </select>
      </label>
      <label>
        Reviewer
        <select
          value={filters.reviewer}
          onChange={(event) => filter({ reviewer: event.target.value as MemoryFilters["reviewer"] })}
        >
          {REVIEWERS.map((r) => (
            <option key={r.value} value={r.value}>
              {r.label}
            </option>
          ))}
        </select>
      </label>
      <label className="grow">
        Search
        <input
          type="search"
          maxLength={200}
          placeholder="Reason, typology, action, case"
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
      </label>
      <button type="submit">Search</button>
    </form>
  );
}

function Row({ record }: { record: MemoryRecord }) {
  const [open, setOpen] = useState(false);
  const features = Object.entries(record.features);
  return (
    <Fragment>
      <tr>
        <td className="mono">{record.case_id}</td>
        <td>{record.rule_id}</td>
        <td>
          <span className={`severity severity-${record.severity}`}>{SEVERITY_LABELS[record.severity]}</span>
        </td>
        <td>{humanise(record.typology)}</td>
        <td>{humanise(record.recommended_action)}</td>
        <td className="mono">{Math.round(record.confidence * 100)}%</td>
        <td>{decisionLabel(record)}</td>
        <td>{reviewerLabel(record)}</td>
        <td className="reason-cell">{record.reason ?? <span className="muted">–</span>}</td>
        <td className="mono">{when(record.investigated_at)}</td>
        <td>
          <button
            type="button"
            className="ghost"
            aria-expanded={open}
            aria-controls={`features-${record.case_id}`}
            onClick={() => setOpen(!open)}
          >
            {open ? "Hide" : "Features"}
          </button>
        </td>
      </tr>
      {open && (
        <tr id={`features-${record.case_id}`} className="features-row">
          <td colSpan={11}>
            <p className="small">
              <span className="muted">Flag reason: </span>
              {record.flag_reason}
            </p>
            {features.length === 0 ? (
              <p className="muted small">No features.</p>
            ) : (
              <dl className="features">
                {features.map(([name, value]) => (
                  <div key={name}>
                    <dt>{name}</dt>
                    <dd className="mono">{Number.isInteger(value) ? value : value.toFixed(3)}</dd>
                  </div>
                ))}
              </dl>
            )}
            <p className="muted small">
              Investigated by {record.model ?? "no model (fast-forward or baseline)"}
              {Object.keys(record.playbooks).length > 0 &&
                ` with playbooks ${Object.entries(record.playbooks)
                  .map(([name, version]) => `${name} v${version}`)
                  .join(", ")}`}
              {record.reviewed_at && ` · reviewed ${when(record.reviewed_at)}`}
            </p>
          </td>
        </tr>
      )}
    </Fragment>
  );
}

export function Memory() {
  const filters = useConsole((state) => state.memory);
  const page = useConsole((state) => state.pageMemory);
  const memory = useMemory(filters);

  let body;
  if (memory.isPending) body = <p className="muted">Loading…</p>;
  else if (memory.isError) {
    body = (
      <p className="error" role="alert">
        Could not load memory: {errorText(memory.error)}
      </p>
    );
  } else if (!memory.data.enabled) {
    body = <p className="note">Memory is off in this world: past cases are not being kept or searched.</p>;
  } else if (memory.data.records.length === 0) {
    body = <p className="empty">No past cases match.</p>;
  } else {
    const { total, records } = memory.data;
    const first = filters.offset + 1;
    const last = filters.offset + records.length;
    body = (
      <>
        <div className="table-wrap">
          <table className="console-table">
            <caption className="visually-hidden">Past cases, newest first</caption>
            <thead>
              <tr>
                <th scope="col">Case</th>
                <th scope="col">Rule</th>
                <th scope="col">Severity</th>
                <th scope="col">Typology</th>
                <th scope="col">Action</th>
                <th scope="col">Confidence</th>
                <th scope="col">Decision</th>
                <th scope="col">Reviewed by</th>
                <th scope="col">Reason</th>
                <th scope="col">Investigated</th>
                <th scope="col">
                  <span className="visually-hidden">Details</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {records.map((record) => (
                <Row key={record.case_id} record={record} />
              ))}
            </tbody>
          </table>
        </div>
        <div className="pager">
          <button type="button" disabled={filters.offset === 0} onClick={() => page(Math.max(0, filters.offset - MEMORY_PAGE))}>
            Previous
          </button>
          <span className="muted" aria-live="polite">
            {first} to {last} of {total}
          </span>
          <button type="button" disabled={last >= total} onClick={() => page(filters.offset + MEMORY_PAGE)}>
            Next
          </button>
        </div>
      </>
    );
  }

  return (
    <section className="panel console-section" aria-labelledby="memory-title">
      <h2 id="memory-title">Memory</h2>
      <p className="muted small">
        Past cases the investigator can look up, newest first, with the reviewer's verdict and reason. Cases decided by
        the simulated reviewer are labelled so.
      </p>
      <Filters />
      {body}
    </section>
  );
}
