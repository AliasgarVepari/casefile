import { AREA_LABELS, plainValue, when } from "./format";
import { errorText, useChanges } from "./queries";
import { useConsole } from "./store";
import type { Area, Change } from "./types";

function Entry({ change }: { change: Change }) {
  const hasValues = change.before !== null || change.after !== null;
  return (
    <li className="change">
      <div className="change-head">
        <time className="mono muted" dateTime={change.at}>
          {when(change.at)}
        </time>
        <span className="pill">{AREA_LABELS[change.area]}</span>
        <span className="mono">{change.target}</span>
      </div>
      <p>{change.summary}</p>
      {hasValues && (
        <details>
          <summary>Before and after</summary>
          <div className="before-after">
            <div>
              <h4>Before</h4>
              <pre className="mono">{plainValue(change.before)}</pre>
            </div>
            <div>
              <h4>After</h4>
              <pre className="mono">{plainValue(change.after)}</pre>
            </div>
          </div>
        </details>
      )}
    </li>
  );
}

export function ChangeLog() {
  const area = useConsole((state) => state.area);
  const setArea = useConsole((state) => state.setArea);
  const changes = useChanges(area);

  let body;
  if (changes.isPending) body = <p className="muted">Loading…</p>;
  else if (changes.isError) {
    body = (
      <p className="error" role="alert">
        Could not load the change log: {errorText(changes.error)}
      </p>
    );
  } else if (changes.data.length === 0) {
    body = <p className="empty">No changes{area ? ` to ${AREA_LABELS[area].toLowerCase()}` : ""} yet.</p>;
  } else {
    const newest = [...changes.data].sort((a, b) => b.change_id - a.change_id);
    body = (
      <ol className="changes" aria-label="Changes, newest first">
        {newest.map((change) => (
          <Entry key={change.change_id} change={change} />
        ))}
      </ol>
    );
  }

  return (
    <section className="panel console-section" aria-labelledby="changes-title">
      <h2 id="changes-title">Change log</h2>
      <p className="muted small">Every change to settings, playbooks, lesson drafts and rules, newest first.</p>
      <div className="filters">
        <label>
          Area
          <select value={area} onChange={(event) => setArea(event.target.value as Area | "")}>
            <option value="">All areas</option>
            {(Object.keys(AREA_LABELS) as Area[]).map((a) => (
              <option key={a} value={a}>
                {AREA_LABELS[a]}
              </option>
            ))}
          </select>
        </label>
      </div>
      {body}
    </section>
  );
}
