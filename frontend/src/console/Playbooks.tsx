import { useState, type FormEvent } from "react";
import { LESSON_MAX_CHARS, lessonSource, when } from "./format";
import {
  errorText,
  useAddLesson,
  useChangeLesson,
  useDeleteLesson,
  usePlaybooks,
  useReorder,
  useRestore,
  useVersion,
  useVersions,
} from "./queries";
import { useConsole } from "./store";
import type { Lesson, Playbook } from "./types";

function PlaybookList({ playbooks, selected }: { playbooks: Playbook[]; selected: string }) {
  const select = useConsole((state) => state.selectPlaybook);
  return (
    <nav className="panel playbook-list" aria-labelledby="playbooks-title">
      <h2 id="playbooks-title">Playbooks</h2>
      <ul className="case-list">
        {playbooks.map((playbook) => (
          <li key={playbook.name}>
            <button
              type="button"
              className={`case-row playbook-row${playbook.name === selected ? " selected" : ""}`}
              aria-current={playbook.name === selected ? "true" : undefined}
              onClick={() => select(playbook.name)}
            >
              <span className="case-main">
                <span>{playbook.title}</span>
                <span className="muted small">
                  {playbook.lessons.length} {playbook.lessons.length === 1 ? "lesson" : "lessons"}
                </span>
              </span>
              <span className="case-side small">
                <span>v{playbook.version}</span>
                <span className="mono muted" title="Tokens the enabled lessons add to the prompt, and the limit">
                  {playbook.tokens}/{playbook.max_tokens} tokens
                </span>
              </span>
            </button>
          </li>
        ))}
      </ul>
    </nav>
  );
}

type RowProps = { playbook: string; lesson: Lesson; index: number; order: string[] };

function LessonRow({ playbook, lesson, index, order }: RowProps) {
  const editing = useConsole((state) => state.lessonEdits[lesson.lesson_id]);
  const editLesson = useConsole((state) => state.editLesson);
  const [confirming, setConfirming] = useState(false);
  const change = useChangeLesson();
  const remove = useDeleteLesson();
  const reorder = useReorder();
  const busy = change.isPending || remove.isPending || reorder.isPending;
  const error = change.error ?? remove.error ?? reorder.error;
  const id = lesson.lesson_id;

  const move = (by: -1 | 1) => {
    const next = [...order];
    const target = index + by;
    const other = next[target];
    if (other === undefined) return;
    next[target] = id;
    next[index] = other;
    reorder.mutate({ playbook, lessonIds: next });
  };
  const save = () => {
    if (editing === undefined) return;
    change.mutate(
      { playbook, lessonId: id, change: { text: editing.trim() } },
      { onSuccess: () => editLesson(id, null) },
    );
  };

  return (
    <li className={`lesson${lesson.enabled ? "" : " lesson-off"}`} aria-label={`Lesson ${index + 1}`}>
      {editing === undefined ? (
        <p className="lesson-text">{lesson.text}</p>
      ) : (
        <div className="lesson-edit">
          <label htmlFor={`lesson-text-${id}`}>Edit lesson {index + 1}</label>
          <textarea
            id={`lesson-text-${id}`}
            rows={3}
            value={editing}
            onChange={(event) => editLesson(id, event.target.value)}
          />
          <p className="muted small">
            {editing.trim().length} of {LESSON_MAX_CHARS} characters
          </p>
          <div className="decide-buttons">
            <button type="button" className="primary" disabled={busy || !editing.trim()} onClick={save}>
              Save
            </button>
            <button type="button" className="ghost" disabled={busy} onClick={() => editLesson(id, null)}>
              Cancel
            </button>
          </div>
        </div>
      )}
      <p className="muted small">
        {lessonSource(lesson)} · changed {when(lesson.updated_at)}
        {!lesson.enabled && " · off: not in the prompt"}
      </p>
      <div className="lesson-actions">
        <label className="switch">
          <input
            type="checkbox"
            role="switch"
            checked={lesson.enabled}
            disabled={busy}
            aria-label={`Lesson ${index + 1} on`}
            onChange={(event) => change.mutate({ playbook, lessonId: id, change: { enabled: event.target.checked } })}
          />
          <span>{lesson.enabled ? "On" : "Off"}</span>
        </label>
        {editing === undefined && (
          <button type="button" className="ghost" disabled={busy} onClick={() => editLesson(id, lesson.text)}>
            Edit
          </button>
        )}
        <button
          type="button"
          className="ghost"
          disabled={busy || index === 0}
          aria-label={`Move lesson ${index + 1} up`}
          onClick={() => move(-1)}
        >
          ↑ Up
        </button>
        <button
          type="button"
          className="ghost"
          disabled={busy || index === order.length - 1}
          aria-label={`Move lesson ${index + 1} down`}
          onClick={() => move(1)}
        >
          ↓ Down
        </button>
        {confirming ? (
          <span className="confirm" role="group" aria-label="Confirm deletion">
            <span>Delete this lesson?</span>
            <button
              type="button"
              className="ghost danger"
              disabled={busy}
              onClick={() => remove.mutate({ playbook, lessonId: id }, { onSettled: () => setConfirming(false) })}
            >
              Yes, delete
            </button>
            <button type="button" className="ghost" onClick={() => setConfirming(false)}>
              Keep it
            </button>
          </span>
        ) : (
          <button type="button" className="ghost" disabled={busy} onClick={() => setConfirming(true)}>
            Delete
          </button>
        )}
      </div>
      {error && (
        <p className="error" role="alert">
          {errorText(error)}
        </p>
      )}
    </li>
  );
}

function AddLesson({ playbook }: { playbook: string }) {
  const text = useConsole((state) => state.newLesson[playbook] ?? "");
  const write = useConsole((state) => state.writeNewLesson);
  const add = useAddLesson();
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!text.trim()) return;
    add.mutate({ playbook, text: text.trim() }, { onSuccess: () => write(playbook, "") });
  };
  return (
    <form className="decide add-lesson" onSubmit={submit}>
      <h3>Add a lesson</h3>
      <label htmlFor={`new-lesson-${playbook}`}>New lesson</label>
      <textarea
        id={`new-lesson-${playbook}`}
        rows={3}
        value={text}
        onChange={(event) => {
          write(playbook, event.target.value);
          if (add.error) add.reset();
        }}
      />
      <p className="muted small">
        {text.trim().length} of {LESSON_MAX_CHARS} characters. Write about the pattern, not one case: code refuses
        IDs, fingerprints and addresses.
      </p>
      <div className="decide-buttons">
        <button type="submit" className="primary" disabled={add.isPending || !text.trim()}>
          Add lesson
        </button>
      </div>
      {add.error && (
        <p className="error" role="alert">
          {errorText(add.error)}
        </p>
      )}
    </form>
  );
}

function Versions({ playbook }: { playbook: Playbook }) {
  const versions = useVersions(playbook.name);
  const viewing = useConsole((state) => state.viewing);
  const view = useConsole((state) => state.view);
  const shown = useVersion(playbook.name, viewing);
  const restore = useRestore();

  return (
    <section className="versions" aria-labelledby="versions-title">
      <h3 id="versions-title">Versions</h3>
      <p className="muted small">Every change makes a new version. Restoring an old one makes a new version too.</p>
      {versions.isPending && <p className="muted">Loading…</p>}
      {versions.isError && <p className="error">{errorText(versions.error)}</p>}
      {versions.data && versions.data.length === 0 && <p className="muted">No versions yet: nothing written.</p>}
      {versions.data && versions.data.length > 0 && (
        <div className="table-wrap">
          <table className="console-table">
            <thead>
              <tr>
                <th scope="col">Version</th>
                <th scope="col">Made</th>
                <th scope="col">Change</th>
                <th scope="col">Lessons</th>
                <th scope="col">
                  <span className="visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {versions.data.map((info) => {
                const current = info.version === playbook.version;
                return (
                  <tr key={info.version} className={viewing === info.version ? "selected" : undefined}>
                    <td className="mono">
                      v{info.version}
                      {current && <span className="muted"> (current)</span>}
                    </td>
                    <td className="mono">{when(info.created_at)}</td>
                    <td>{info.note || "–"}</td>
                    <td>
                      {info.lessons} ({info.enabled} on)
                    </td>
                    <td className="row-actions">
                      <button
                        type="button"
                        className="ghost"
                        aria-label={`View version ${info.version}`}
                        aria-pressed={viewing === info.version}
                        onClick={() => view(viewing === info.version ? null : info.version)}
                      >
                        View
                      </button>
                      <button
                        type="button"
                        className="ghost"
                        aria-label={`Restore version ${info.version}`}
                        disabled={current || restore.isPending}
                        onClick={() =>
                          restore.mutate({ playbook: playbook.name, version: info.version }, { onSuccess: () => view(null) })
                        }
                      >
                        Restore
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {restore.error && (
        <p className="error" role="alert">
          {errorText(restore.error)}
        </p>
      )}
      {viewing !== null && (
        <section className="version-view" aria-labelledby="version-view-title">
          <div className="panel-head">
            <h4 id="version-view-title">Version {viewing}, read-only</h4>
            <button type="button" className="ghost" onClick={() => view(null)}>
              Close
            </button>
          </div>
          {shown.isPending && <p className="muted">Loading…</p>}
          {shown.isError && <p className="error">{errorText(shown.error)}</p>}
          {shown.data && (
            <>
              {shown.data.note && <p className="muted small">{shown.data.note}</p>}
              {shown.data.lessons.length === 0 ? (
                <p className="muted">No lessons in this version.</p>
              ) : (
                <ol className="lessons-readonly">
                  {shown.data.lessons.map((lesson) => (
                    <li key={lesson.lesson_id} className={lesson.enabled ? undefined : "lesson-off"}>
                      <p className="lesson-text">{lesson.text}</p>
                      <p className="muted small">
                        {lessonSource(lesson)}
                        {!lesson.enabled && " · off"}
                      </p>
                    </li>
                  ))}
                </ol>
              )}
            </>
          )}
        </section>
      )}
    </section>
  );
}

function PlaybookDetail({ playbook }: { playbook: Playbook }) {
  const order = playbook.lessons.map((l) => l.lesson_id);
  return (
    <section className="panel" aria-labelledby="playbook-title">
      <div className="panel-head">
        <h2 id="playbook-title">{playbook.title}</h2>
        <span className="muted small">
          v{playbook.version} · {playbook.tokens} of {playbook.max_tokens} tokens
        </span>
      </div>
      <p className="muted small">
        The investigator reads this playbook's lessons that are on, in this order, with the general one.
        {playbook.created_at && ` Last change ${when(playbook.created_at)}${playbook.note ? `: ${playbook.note}` : ""}.`}
      </p>
      {playbook.lessons.length === 0 ? (
        <p className="empty">No lessons yet.</p>
      ) : (
        <ol className="lessons">
          {playbook.lessons.map((lesson, index) => (
            <LessonRow key={lesson.lesson_id} playbook={playbook.name} lesson={lesson} index={index} order={order} />
          ))}
        </ol>
      )}
      <AddLesson playbook={playbook.name} />
      <Versions playbook={playbook} />
    </section>
  );
}

export function Playbooks() {
  const playbooks = usePlaybooks();
  const selected = useConsole((state) => state.playbook);
  if (playbooks.isPending) return <p className="empty console-loading">Loading playbooks…</p>;
  if (playbooks.isError) {
    return (
      <p className="error console-loading" role="alert">
        Could not load the playbooks: {errorText(playbooks.error)}
      </p>
    );
  }
  const shown = playbooks.data.find((p) => p.name === selected) ?? playbooks.data[0];
  return (
    <div className="console-split playbooks">
      <PlaybookList playbooks={playbooks.data} selected={shown?.name ?? ""} />
      {shown ? <PlaybookDetail key={shown.name} playbook={shown} /> : <p className="empty">No playbooks.</p>}
    </div>
  );
}
