import { humanise } from "../format";
import { describeDefinition } from "./describe";
import { asJson, parseJson } from "./format";
import type { RuleDefinition } from "./types";

// A rule definition: its name and description, the rule in words, and the JSON behind a toggle.
export function DefinitionView({ definition, words }: { definition: RuleDefinition; words?: string }) {
  return (
    <div className="definition">
      <p>
        <strong>{definition.name}</strong> <span className="muted small">· looks for {humanise(definition.typology)}</span>
      </p>
      <p className="small">{definition.description}</p>
      <pre className="rule-words">{words ?? describeDefinition(definition)}</pre>
      <details>
        <summary>Definition as JSON</summary>
        <pre className="mono payload">{asJson(definition)}</pre>
      </details>
    </div>
  );
}

// The words for JSON a person is typing, when it parses into something shaped like a rule.
function preview(text: string): string | null {
  const parsed = parseJson(text);
  if (!parsed.ok) return null;
  const value = parsed.value;
  if (typeof value !== "object" || value === null || !Array.isArray((value as { conditions?: unknown }).conditions)) {
    return null;
  }
  try {
    return describeDefinition(value as RuleDefinition);
  } catch {
    return null;
  }
}

type EditorProps = { id: string; label: string; text: string; onChange: (text: string) => void };

// A definition edited as JSON. Code on the server checks it before a backtest or a save.
export function DefinitionEditor({ id, label, text, onChange }: EditorProps) {
  const parsed = parseJson(text);
  const words = parsed.ok ? preview(text) : null;
  return (
    <div className="definition-editor">
      <label htmlFor={id}>{label}</label>
      <textarea
        id={id}
        className="mono"
        rows={14}
        spellCheck={false}
        value={text}
        aria-describedby={`${id}-help`}
        onChange={(event) => onChange(event.target.value)}
      />
      <p id={`${id}-help`} className="muted small">
        JSON in the rule language. Code checks it before a backtest, a save or an approval and lists every problem.
      </p>
      {!parsed.ok && <p className="error small">{parsed.error}</p>}
      {words && (
        <>
          <h5>Your edit in words</h5>
          <pre className="rule-words">{words}</pre>
        </>
      )}
    </div>
  );
}
