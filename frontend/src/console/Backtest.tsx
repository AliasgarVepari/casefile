import { SEVERITY_LABELS } from "../format";
import type { Severity } from "../types";
import { count, KNOWN_LABELS, when } from "./format";
import type { BacktestResult, Example, Outcomes } from "./types";

const ROWS: { key: "flagged" | "gained" | "lost"; label: string }[] = [
  { key: "flagged", label: "Flagged after the change" },
  { key: "gained", label: "Gained: flagged only after" },
  { key: "lost", label: "Lost: flagged only before" },
];

function severityLabel(severity: string): string {
  return severity in SEVERITY_LABELS ? SEVERITY_LABELS[severity as Severity] : severity;
}

function OutcomeRow({ label, outcomes, others }: { label: string; outcomes: Outcomes; others: boolean }) {
  return (
    <tr>
      <th scope="row">{label}</th>
      <td>{outcomes.groups}</td>
      <td>{outcomes.accounts}</td>
      <td className="mono">
        {outcomes.high}/{outcomes.medium}/{outcomes.low}
      </td>
      <td>{outcomes.person_fraud}</td>
      <td>{outcomes.person_not_fraud}</td>
      <td>{outcomes.ai_fraud}</td>
      <td>{outcomes.ai_not_fraud}</td>
      <td>{outcomes.not_investigated}</td>
      {others && <td>{outcomes.also_flagged_by_others}</td>}
    </tr>
  );
}

function Examples({ title, examples }: { title: string; examples: Example[] }) {
  if (examples.length === 0) return null;
  return (
    <>
      <h5>{title}</h5>
      <ul className="examples">
        {examples.map((example, index) => (
          <li key={`${example.at}-${index}`}>
            <span className={`severity severity-${example.severity}`}>{severityLabel(example.severity)}</span>{" "}
            <span className="mono small">{example.account_ids.join(", ")}</span>{" "}
            <span className="muted small">
              {when(example.at)} · {count(example.events, "event")} · {KNOWN_LABELS[example.known] ?? example.known}
            </span>
            <p className="small">{example.reason}</p>
          </li>
        ))}
      </ul>
    </>
  );
}

// A backtest: code replays the collected data with and without the change and counts. Nothing
// here comes from the AI.
export function BacktestView({ result, title = "Backtest" }: { result: BacktestResult; title?: string }) {
  const others = result.kind === "new_rule";
  return (
    <section className="backtest" aria-label={title}>
      <h4>
        {title} <span className="pill counted">Counted by code</span>
      </h4>
      <p className="muted small">
        Code replayed {count(result.events, "event")} ({count(result.accounts_seen, "account")}) from{" "}
        {when(result.first_event_at)} to {when(result.last_event_at)} through detection, as it is and{" "}
        {others ? (
          "with the proposed rule added"
        ) : (
          <>
            with the change to <span className="mono">{result.rule_id}</span>
          </>
        )}
        , in{" "}
        {result.took_s.toFixed(1)} s. Each count is a group of accounts flagged together.
      </p>
      <div className="table-wrap">
        <table className="console-table backtest-table">
          <thead>
            <tr>
              <th scope="col" rowSpan={2}>
                <span className="visually-hidden">Groups</span>
              </th>
              <th scope="col" rowSpan={2}>
                Groups
              </th>
              <th scope="col" rowSpan={2}>
                Accounts
              </th>
              <th scope="col" rowSpan={2} title="High / medium / low">
                High/med/low
              </th>
              <th scope="colgroup" colSpan={2}>
                A person decided
              </th>
              <th scope="colgroup" colSpan={2}>
                The investigator alone
              </th>
              <th scope="col" rowSpan={2}>
                Never investigated
              </th>
              {others && (
                <th scope="col" rowSpan={2}>
                  Also flagged by other rules
                </th>
              )}
            </tr>
            <tr>
              <th scope="col">Fraud</th>
              <th scope="col">Not fraud</th>
              <th scope="col">Fraud</th>
              <th scope="col">Not fraud</th>
            </tr>
          </thead>
          <tbody>
            {ROWS.map((row) => (
              <OutcomeRow key={row.key} label={row.label} outcomes={result[row.key]} others={others} />
            ))}
          </tbody>
        </table>
      </div>
      <Examples title="Examples gained" examples={result.examples_gained} />
      <Examples title="Examples lost" examples={result.examples_lost} />
      <p className="note small backtest-note">{result.note}</p>
    </section>
  );
}
