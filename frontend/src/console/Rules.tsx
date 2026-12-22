import { humanise, SEVERITY_LABELS } from "../format";
import { BacktestView } from "./Backtest";
import { DefinitionEditor, DefinitionView } from "./Definition";
import { g } from "./describe";
import { asJson, count, parseJson, RULE_MODE_LABELS, when } from "./format";
import {
  DRY_RUNS_SHOWN,
  errorText,
  useBacktest,
  useCollected,
  useDryRuns,
  useEditRule,
  useRestoreRule,
  useRules,
  useRuleVersions,
  useSetRuleMode,
} from "./queries";
import { useConsole } from "./store";
import type { RuleMode, RuleSummary } from "./types";

function ModeBadge({ mode }: { mode: RuleMode }) {
  return <span className={`pill rule-mode mode-${mode}`}>{RULE_MODE_LABELS[mode]}</span>;
}

function Collected() {
  const collected = useCollected();
  if (collected.isPending) return <p className="muted small">Loading…</p>;
  if (collected.isError) return <p className="error small">Could not load the collected data: {errorText(collected.error)}</p>;
  const data = collected.data;
  const totals = Object.entries(data.totals);
  return (
    <section className="collected" aria-labelledby="collected-title">
      <h3 id="collected-title">Collected data</h3>
      <p className="muted small">
        What proposals and backtests read: events kept across worlds, the oldest dropped past the limit.
      </p>
      <dl className="facts">
        <div>
          <dt>Events kept</dt>
          <dd>
            {data.events.toLocaleString("en")} of at most {data.max_events.toLocaleString("en")}
          </dd>
        </div>
        <div>
          <dt>From</dt>
          <dd className="mono">{when(data.first_event_at)}</dd>
        </div>
        <div>
          <dt>To</dt>
          <dd className="mono">{when(data.last_event_at)}</dd>
        </div>
        <div>
          <dt>Accounts</dt>
          <dd>{data.accounts.toLocaleString("en")}</dd>
        </div>
        <div>
          <dt>Cases</dt>
          <dd>{data.cases.toLocaleString("en")}</dd>
        </div>
      </dl>
      {totals.length > 0 && (
        <p className="small">
          Ever collected (only goes up):{" "}
          {totals.map(([name, value]) => `${humanise(name).toLowerCase()} ${value.toLocaleString("en")}`).join(", ")}.
        </p>
      )}
    </section>
  );
}

function RuleList({ rules, selected }: { rules: RuleSummary[]; selected: string }) {
  const select = useConsole((state) => state.selectRule);
  return (
    <nav className="panel" aria-labelledby="rules-title">
      <h2 id="rules-title">Rules</h2>
      <ul className="case-list">
        {rules.map((rule) => (
          <li key={rule.rule_id}>
            <button
              type="button"
              className={`case-row rule-row${rule.rule_id === selected ? " selected" : ""}`}
              aria-current={rule.rule_id === selected ? "true" : undefined}
              onClick={() => select(rule.rule_id)}
            >
              <span className="mono">{rule.rule_id}</span>
              <span className="case-main">
                <span>{rule.name}</span>
                <span className="muted small">
                  {rule.kind === "builtin" ? "Built in" : "Approved from an AI proposal"} · v{rule.version}
                </span>
              </span>
              <ModeBadge mode={rule.mode} />
            </button>
          </li>
        ))}
      </ul>
      <Collected />
    </nav>
  );
}

const MODES: { mode: RuleMode; about: string }[] = [
  { mode: "live", about: "raises flags" },
  { mode: "dry_run", about: "records what it would flag, raises none" },
  { mode: "off", about: "does nothing" },
];

function ModeSwitch({ rule }: { rule: RuleSummary }) {
  const setMode = useSetRuleMode();
  // A built-in rule is code: on or off, never in dry run.
  const modes = MODES.filter((m) => rule.kind === "data" || m.mode !== "dry_run");
  return (
    <div className="mode-switch">
      <div className="decide-buttons" role="group" aria-label={`Mode of ${rule.rule_id}`}>
        {modes.map(({ mode, about }) => (
          <button
            key={mode}
            type="button"
            className={mode === rule.mode ? "primary" : "ghost"}
            aria-pressed={mode === rule.mode}
            title={about}
            disabled={setMode.isPending}
            onClick={() => mode !== rule.mode && setMode.mutate({ ruleId: rule.rule_id, mode })}
          >
            {RULE_MODE_LABELS[mode]}
          </button>
        ))}
      </div>
      <p className="muted small">
        {rule.kind === "builtin"
          ? "A built-in rule is code: live or off. Its thresholds are detection settings."
          : "Live raises flags; dry run records what it would flag and raises none; off does nothing."}{" "}
        Each switch is a new version.
      </p>
      {setMode.error && (
        <p className="error" role="alert">
          {errorText(setMode.error)}
        </p>
      )}
    </div>
  );
}

function EditDefinition({ rule }: { rule: RuleSummary }) {
  const text = useConsole((state) => state.ruleEdits[rule.rule_id]);
  const editRule = useConsole((state) => state.editRule);
  const save = useEditRule();
  const backtest = useBacktest();
  if (!rule.definition) return null;
  if (text === undefined) {
    return (
      <div className="decide-buttons">
        <button type="button" className="ghost" onClick={() => editRule(rule.rule_id, asJson(rule.definition))}>
          Edit the definition
        </button>
      </div>
    );
  }
  const parsed = parseJson(text);
  const error = save.error ?? backtest.error;
  return (
    <section className="decide" aria-label={`Edit ${rule.rule_id}`}>
      <DefinitionEditor
        id={`rule-definition-${rule.rule_id}`}
        label={`Definition of ${rule.rule_id}`}
        text={text}
        onChange={(next) => {
          editRule(rule.rule_id, next);
          save.reset();
        }}
      />
      <div className="decide-buttons">
        <button
          type="button"
          className="ghost"
          disabled={!parsed.ok || backtest.isPending}
          onClick={() =>
            parsed.ok && backtest.mutate({ kind: "edit_rule", rule_id: rule.rule_id, definition: parsed.value })
          }
        >
          {backtest.isPending ? "Backtesting…" : "Backtest"}
        </button>
        <button
          type="button"
          className="primary"
          disabled={!parsed.ok || save.isPending}
          onClick={() =>
            parsed.ok &&
            save.mutate(
              { ruleId: rule.rule_id, definition: parsed.value },
              {
                onSuccess: () => {
                  editRule(rule.rule_id, null);
                  backtest.reset();
                },
              },
            )
          }
        >
          Save as a new version
        </button>
        <button
          type="button"
          className="ghost"
          onClick={() => {
            editRule(rule.rule_id, null);
            backtest.reset();
            save.reset();
          }}
        >
          Cancel
        </button>
      </div>
      {error && (
        <p className="error" role="alert">
          {errorText(error)}
        </p>
      )}
      {backtest.data && <BacktestView result={backtest.data} title="Backtest of your edit" />}
    </section>
  );
}

function DryRunHits({ rule }: { rule: RuleSummary }) {
  const dryRuns = useDryRuns(rule.rule_id, rule.kind === "data");
  return (
    <section className="dry-runs" aria-labelledby="dry-runs-title">
      <h3 id="dry-runs-title">What it would have flagged in dry run</h3>
      <p className="muted small">
        These raised no flag: nobody investigated them. They show what the rule would do if it went live.
      </p>
      {dryRuns.isPending && <p className="muted">Loading…</p>}
      {dryRuns.isError && <p className="error">{errorText(dryRuns.error)}</p>}
      {dryRuns.data && dryRuns.data.total === 0 && <p className="muted">Nothing recorded yet.</p>}
      {dryRuns.data && dryRuns.data.total > 0 && (
        <>
          <p className="small">
            {count(dryRuns.data.total, "match", "matches")} recorded
            {dryRuns.data.total > dryRuns.data.dry_runs.length
              ? `; the newest ${Math.min(DRY_RUNS_SHOWN, dryRuns.data.dry_runs.length)} shown`
              : ""}
            .
          </p>
          <div className="table-wrap">
            <table className="console-table">
              <thead>
                <tr>
                  <th scope="col">When</th>
                  <th scope="col">Severity</th>
                  <th scope="col">Accounts</th>
                  <th scope="col">Reason</th>
                  <th scope="col">Version</th>
                </tr>
              </thead>
              <tbody>
                {dryRuns.data.dry_runs.map((hit) => (
                  <tr key={hit.flag.flag_id}>
                    <td className="mono">{when(hit.flag.created_at)}</td>
                    <td>
                      <span className={`severity severity-${hit.flag.severity}`}>
                        {SEVERITY_LABELS[hit.flag.severity]}
                      </span>
                    </td>
                    <td className="mono">{hit.flag.account_ids.join(", ")}</td>
                    <td className="reason-cell">{hit.flag.reason}</td>
                    <td className="mono">v{hit.version}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}

function RuleVersions({ rule }: { rule: RuleSummary }) {
  const versions = useRuleVersions(rule.rule_id);
  const restore = useRestoreRule();
  return (
    <section className="versions" aria-labelledby="rule-versions-title">
      <h3 id="rule-versions-title">Versions</h3>
      <p className="muted small">Every change makes a new version. Restoring an old one makes a new version too.</p>
      {versions.isPending && <p className="muted">Loading…</p>}
      {versions.isError && <p className="error">{errorText(versions.error)}</p>}
      {versions.data && (
        <div className="table-wrap">
          <table className="console-table">
            <thead>
              <tr>
                <th scope="col">Version</th>
                <th scope="col">Made</th>
                <th scope="col">Mode</th>
                <th scope="col">{rule.kind === "builtin" ? "Thresholds" : "Rule"}</th>
                <th scope="col">Note</th>
                <th scope="col">
                  <span className="visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {versions.data.map((version) => {
                const current = version.version === rule.version;
                return (
                  <tr key={version.version}>
                    <td className="mono">
                      v{version.version}
                      {current && <span className="muted"> (current)</span>}
                    </td>
                    <td className="mono">{when(version.created_at)}</td>
                    <td>{RULE_MODE_LABELS[version.mode]}</td>
                    <td className={rule.kind === "builtin" ? "mono" : undefined}>
                      {rule.kind === "builtin"
                        ? Object.entries(version.thresholds)
                            .map(([name, value]) => `${name} ${g(value)}`)
                            .join(", ")
                        : version.name}
                    </td>
                    <td>{version.note || "–"}</td>
                    <td className="row-actions">
                      <button
                        type="button"
                        className="ghost"
                        aria-label={`Restore ${rule.rule_id} version ${version.version}`}
                        disabled={current || restore.isPending}
                        onClick={() => restore.mutate({ ruleId: rule.rule_id, version: version.version })}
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
    </section>
  );
}

function RuleDetail({ rule }: { rule: RuleSummary }) {
  const setTab = useConsole((state) => state.setTab);
  const openProposal = useConsole((state) => state.openProposal);
  return (
    <section className="panel" aria-labelledby="rule-title">
      <div className="panel-head">
        <h2 id="rule-title">
          {rule.rule_id} {rule.name}
        </h2>
        <ModeBadge mode={rule.mode} />
      </div>
      <p className="meta muted">
        {rule.kind === "builtin" ? "Built in: code, with thresholds" : "Approved from an AI proposal: a definition"} ·
        v{rule.version} · looks for {humanise(rule.typology)}
        {rule.created_at ? ` · changed ${when(rule.created_at)}` : ""}
        {rule.kind === "data" ? ` · ${count(rule.dry_runs, "dry-run match", "dry-run matches")}` : ""}
      </p>
      {rule.proposal_id && (
        <p className="small">
          From proposal{" "}
          <button
            type="button"
            className="link-button mono"
            onClick={() => {
              openProposal(rule.proposal_id);
              setTab("proposals");
            }}
          >
            {rule.proposal_id}
          </button>
        </p>
      )}
      {rule.note && <p className="small">Note: {rule.note}</p>}
      <ModeSwitch rule={rule} />

      {rule.definition ? (
        <>
          <h3>The rule</h3>
          <DefinitionView definition={rule.definition} words={rule.text} />
          <EditDefinition rule={rule} />
          <DryRunHits rule={rule} />
        </>
      ) : (
        <>
          <h3>Thresholds</h3>
          <pre className="rule-words">{rule.text}</pre>
          <p className="muted small">Change them in Settings, under detection. Each change is a new version here.</p>
        </>
      )}
      <RuleVersions rule={rule} />
    </section>
  );
}

export function Rules() {
  const rules = useRules();
  const selected = useConsole((state) => state.rule);
  if (rules.isPending) return <p className="empty console-loading">Loading rules…</p>;
  if (rules.isError) {
    return (
      <p className="error console-loading" role="alert">
        Could not load the rules: {errorText(rules.error)}
      </p>
    );
  }
  const shown = rules.data.find((r) => r.rule_id === selected) ?? rules.data[0];
  return (
    <div className="console-split">
      <RuleList rules={rules.data} selected={shown?.rule_id ?? ""} />
      {shown ? <RuleDetail key={shown.rule_id} rule={shown} /> : <p className="empty">No rules.</p>}
    </div>
  );
}
