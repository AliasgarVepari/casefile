import { memo } from "react";
import { clockTime, RULE_NAMES, SEVERITY_LABELS, STATUS_LABELS } from "../format";
import type { CaseFile } from "../types";

type Props = {
  cases: CaseFile[];
  selected: string | null;
  onSelect: (caseId: string) => void;
};

export const CaseQueue = memo(function CaseQueue({ cases, selected, onSelect }: Props) {
  return (
    <section className="panel queue" aria-labelledby="queue-title">
      <div className="panel-head">
        <h2 id="queue-title">Cases</h2>
        <span className="muted">{cases.length}</span>
      </div>
      {cases.length === 0 ? (
        <p className="empty">No flags yet. Rules raise one when activity looks suspicious.</p>
      ) : (
        <ul className="case-list">
          {cases.map((file) => (
            <li key={file.case_id}>
              <button
                type="button"
                className={`case-row${file.case_id === selected ? " selected" : ""}`}
                aria-current={file.case_id === selected ? "true" : undefined}
                onClick={() => onSelect(file.case_id)}
              >
                <span className={`severity severity-${file.flag.severity}`}>{SEVERITY_LABELS[file.flag.severity]}</span>
                <span className="case-main">
                  <span className="case-title">
                    {file.flag.rule_id} {RULE_NAMES[file.flag.rule_id]}
                  </span>
                  <span className="mono muted case-accounts">{file.flag.account_ids.join(", ")}</span>
                </span>
                <span className="case-side">
                  <span className={`status status-${file.status}`}>{STATUS_LABELS[file.status]}</span>
                  <time className="mono muted" dateTime={file.created_at}>
                    {clockTime(file.created_at)}
                  </time>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
});
