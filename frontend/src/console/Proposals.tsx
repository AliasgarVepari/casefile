import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { ChangeCard } from "./ChangeCard";
import { g } from "./describe";
import { CAUSE_LABELS, compactJson, count, PROPOSAL_STATUS_LABELS, TRIGGER_LABELS, when } from "./format";
import { errorText, KEYS, useProposals, useRound, useRules, useRunRound, useSetSchedule } from "./queries";
import { useConsole } from "./store";
import type { Proposal, RoundView, RuleSummary, TriggerKind } from "./types";

const TRIGGERS: TriggerKind[] = ["time", "events", "investigated", "reviewed"];

function ScheduleEditor({ round }: { round: RoundView }) {
  const [trigger, setTrigger] = useState<TriggerKind>(round.schedule.trigger);
  const [every, setEvery] = useState(g(round.schedule.every));
  const save = useSetSchedule();
  const [low, high, unit] = round.ranges[trigger] ?? [0, 0, ""];
  const value = Number(every);
  const valid = every.trim() !== "" && Number.isFinite(value);
  const changed = trigger !== round.schedule.trigger || value !== round.schedule.every;

  return (
    <form
      className="schedule"
      // Code on the server checks the range and says what it is.
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (valid && changed) save.mutate({ trigger, every: value });
      }}
    >
      <h4>When a round starts by itself</h4>
      <div className="filters">
        <label>
          Trigger
          <select
            value={trigger}
            onChange={(event) => {
              setTrigger(event.target.value as TriggerKind);
              save.reset();
            }}
          >
            {TRIGGERS.map((t) => (
              <option key={t} value={t}>
                {TRIGGER_LABELS[t]}
              </option>
            ))}
          </select>
        </label>
        <label>
          Every ({unit})
          <input
            type="number"
            min={low}
            max={high}
            step="any"
            value={every}
            aria-describedby="schedule-range"
            onChange={(event) => {
              setEvery(event.target.value);
              save.reset();
            }}
          />
        </label>
        <button type="submit" className="primary" disabled={!valid || !changed || save.isPending}>
          Save schedule
        </button>
      </div>
      <p id="schedule-range" className="muted small">
        From {g(low)} to {g(high)} {unit}. Counting starts again from now when the schedule changes.
      </p>
      {save.error && (
        <p className="error" role="alert">
          {errorText(save.error)}
        </p>
      )}
    </form>
  );
}

// Days come as fractions: two decimals are enough to read.
function progressText(progress: number): string {
  if (progress > 0 && progress < 0.01) return "under 0.01";
  return g(Number(progress.toFixed(2)));
}

function RoundPanel({ round }: { round: RoundView }) {
  const run = useRunRound();
  const { schedule } = round;
  return (
    <section className="round" aria-labelledby="round-title">
      <div className="panel-head">
        <h3 id="round-title">Rounds of proposals</h3>
        <span className={`status ${round.running ? "status-investigating" : "status-queued"}`} role="status">
          {round.running ? "A round is running…" : "No round running"}
        </span>
      </div>
      <dl className="facts">
        <div>
          <dt>Trigger</dt>
          <dd>
            {TRIGGER_LABELS[schedule.trigger]}, every {g(schedule.every)} {round.unit}
          </dd>
        </div>
        <div>
          <dt>Next round</dt>
          <dd>
            {round.due_in} ({progressText(round.progress)} of {g(schedule.every)} {round.unit} so far)
          </dd>
        </div>
        <div>
          <dt>Last round</dt>
          <dd>{when(schedule.last_round_at)}</dd>
        </div>
        <div>
          <dt>Rounds left today</dt>
          <dd>{round.rounds_left_today}</dd>
        </div>
      </dl>
      {round.problem && (
        <div className="problem">
          <p>The last round's problem: {round.problem}</p>
        </div>
      )}
      <p className="note small">
        A round asks the AI model to read summaries of the collected data and propose changes, which code then
        backtests. It uses the model: on a paid key it costs money. Each round counts toward the rounds left today and
        uses one of the day's live investigations. Nothing changes until a person approves a change.
      </p>
      <div className="decide-buttons">
        <button type="button" className="primary" disabled={round.running || run.isPending || round.rounds_left_today <= 0} onClick={() => run.mutate()}>
          {round.running ? "Round running…" : "Run a round now"}
        </button>
      </div>
      {run.error && (
        <p className="error" role="alert">
          {errorText(run.error)}
        </p>
      )}
      <ScheduleEditor key={`${schedule.trigger}-${schedule.every}`} round={round} />
    </section>
  );
}

// When a round ends, read the proposals again.
function useRoundEnd(running: boolean | undefined) {
  const client = useQueryClient();
  const before = useRef(running);
  useEffect(() => {
    if (before.current === true && running === false) {
      void client.invalidateQueries({ queryKey: KEYS.proposals });
      void client.invalidateQueries({ queryKey: KEYS.allChanges });
    }
    before.current = running;
  }, [running, client]);
}

function Facts({ proposal }: { proposal: Proposal }) {
  const data = proposal.data;
  const number = (key: string) => (typeof data[key] === "number" ? (data[key] as number) : null);
  const text = (key: string) => (typeof data[key] === "string" ? (data[key] as string) : null);
  const events = number("events");
  return (
    <details className="ai-steps">
      <summary>What the AI looked at ({count(proposal.steps.length, "step")})</summary>
      <p className="small">
        {proposal.model ? `Model ${proposal.model}` : "No model"}
        {proposal.input_tokens !== null || proposal.output_tokens !== null
          ? ` · ${proposal.input_tokens ?? 0} in, ${proposal.output_tokens ?? 0} out tokens`
          : ""}
      </p>
      {events !== null && (
        <p className="small">
          The round read {count(events, "collected event")}, {count(number("accounts") ?? 0, "account")} and{" "}
          {count(number("cases") ?? 0, "case")}, from {when(text("from"))} to {when(text("to"))}.
        </p>
      )}
      {proposal.steps.length === 0 ? (
        <p className="muted small">No tool calls.</p>
      ) : (
        <ol className="steps">
          {proposal.steps.map((step, index) => (
            <li key={index} className={step.error ? "error" : undefined}>
              <span className="mono">{step.tool}</span>
              <span className="mono muted">{compactJson(step.arguments)}</span>
              <span>
                {step.error ? "Refused: " : "→ "}
                {step.summary}
              </span>
            </li>
          ))}
        </ol>
      )}
    </details>
  );
}

type ViewProps = { proposal: Proposal; rules: Map<string, RuleSummary>; onOpen: (proposalId: string) => void };

export function ProposalView({ proposal, rules, onOpen }: ViewProps) {
  const waiting = proposal.changes.filter((c) => c.status === "waiting" && c.problem === null).length;
  return (
    <article
      className={`proposal proposal-${proposal.status}`}
      id={`proposal-${proposal.proposal_id}`}
      aria-label={`Proposal ${proposal.proposal_id}`}
    >
      <div className="panel-head">
        <h3>
          Proposal <span className="mono">{proposal.proposal_id}</span>
        </h3>
        <span className={`status proposal-status-${proposal.status}`}>{PROPOSAL_STATUS_LABELS[proposal.status]}</span>
      </div>
      <p className="meta muted">
        {when(proposal.created_at)} · {CAUSE_LABELS[proposal.cause]} · {count(proposal.changes.length, "change")}
        {waiting > 0 ? `, ${waiting} waiting for a person` : ""}
      </p>

      {proposal.merged_into && (
        <p className="merged">
          Merged into{" "}
          <button type="button" className="link-button mono" onClick={() => onOpen(proposal.merged_into ?? "")}>
            {proposal.merged_into}
          </button>
          : a later round reviewed these changes with newer data. Decide on that one.
        </p>
      )}
      {proposal.merged_from.length > 0 && (
        <p className="merged">
          Merged from{" "}
          {proposal.merged_from.map((id, index) => (
            <span key={id}>
              {index > 0 && ", "}
              <button type="button" className="link-button mono" onClick={() => onOpen(id)}>
                {id}
              </button>
            </span>
          ))}
          : this proposal replaces them.
        </p>
      )}
      {proposal.problem && (
        <div className="problem">
          <p>{proposal.problem}</p>
        </div>
      )}
      {proposal.summary && (
        <div className="ai-written">
          <h5>The AI's summary</h5>
          <blockquote className="reason">{proposal.summary}</blockquote>
        </div>
      )}
      {proposal.conflicts.length > 0 && (
        <section className="conflicts" aria-label="Conflicts">
          <h4>Conflicts between the proposals merged</h4>
          <ul>
            {proposal.conflicts.map((conflict, index) => (
              <li key={`${conflict.target}-${index}`}>
                <span className="mono">{conflict.target}</span>: {conflict.description}{" "}
                <span className="muted small">(originals: {conflict.changes.join(", ")})</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {proposal.changes.length > 0 && (
        <ol className="proposed-changes">
          {proposal.changes.map((change) => (
            <ChangeCard key={change.change_id} proposal={proposal} change={change} rules={rules} onOpen={onOpen} />
          ))}
        </ol>
      )}
      <Facts proposal={proposal} />
    </article>
  );
}

function Library({ proposals, onOpen }: { proposals: Proposal[]; onOpen: (proposalId: string) => void }) {
  const opened = useConsole((state) => state.proposal);
  return (
    <ul className="case-list library">
      {proposals.map((proposal) => {
        const selected = proposal.proposal_id === opened;
        return (
          <li key={proposal.proposal_id}>
            <button
              type="button"
              className={`case-row proposal-row${selected ? " selected" : ""}`}
              aria-current={selected ? "true" : undefined}
              onClick={() => onOpen(proposal.proposal_id)}
            >
              <span className={`status proposal-status-${proposal.status}`}>
                {PROPOSAL_STATUS_LABELS[proposal.status]}
              </span>
              <span className="case-main">
                <span className="mono">{proposal.proposal_id}</span>
                <span className="muted small draft-text">
                  {proposal.problem ??
                    (proposal.merged_into ? `merged into ${proposal.merged_into}` : proposal.summary ?? "")}
                </span>
              </span>
              <span className="case-side small">
                <span>{count(proposal.changes.length, "change")}</span>
                <time className="mono muted" dateTime={proposal.created_at}>
                  {when(proposal.created_at)}
                </time>
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

function scrollTo(elementId: string) {
  const element = document.getElementById(elementId);
  element?.scrollIntoView?.({ block: "start", behavior: "smooth" });
}

export function Proposals() {
  const round = useRound();
  const proposals = useProposals();
  const rules = useRules();
  const opened = useConsole((state) => state.proposal);
  const openProposal = useConsole((state) => state.openProposal);
  useRoundEnd(round.data?.running);

  const list = [...(proposals.data ?? [])].sort((a, b) => (a.created_at < b.created_at ? 1 : -1));
  const waiting = list.filter((p) => p.status === "waiting");
  const byId = new Map(list.map((p) => [p.proposal_id, p]));
  const ruleMap = new Map((rules.data ?? []).map((r) => [r.rule_id, r]));
  const shown = opened ? byId.get(opened) : undefined;

  // A waiting proposal is already shown in full at the top: go there. Others open below.
  const onOpen = (proposalId: string) => {
    if (byId.get(proposalId)?.status === "waiting") {
      openProposal(null);
      scrollTo(`proposal-${proposalId}`);
    } else {
      openProposal(proposalId);
    }
  };
  // Opened from elsewhere (a rule that came from a proposal): bring it into view.
  const shownId = shown?.proposal_id;
  const shownWaiting = shown?.status === "waiting";
  useEffect(() => {
    if (shownId) scrollTo(shownWaiting ? `proposal-${shownId}` : "opened-proposal");
  }, [shownId, shownWaiting]);

  let body;
  if (proposals.isPending) body = <p className="muted">Loading…</p>;
  else if (proposals.isError) {
    body = (
      <p className="error" role="alert">
        Could not load the proposals: {errorText(proposals.error)}
      </p>
    );
  } else {
    body = (
      <>
        <section className="waiting-proposals" aria-labelledby="waiting-title">
          <h3 id="waiting-title">Waiting for a decision</h3>
          {waiting.length === 0 ? (
            <p className="empty">
              No proposal is waiting. When a round runs while earlier proposals still wait, the AI reviews them with
              the new data and makes one final proposal, so there is only ever one to decide on.
            </p>
          ) : (
            waiting.map((proposal) => (
              <ProposalView key={proposal.proposal_id} proposal={proposal} rules={ruleMap} onOpen={onOpen} />
            ))
          )}
        </section>
        <section className="proposal-library" aria-labelledby="library-title">
          <h3 id="library-title">Proposal library</h3>
          <p className="muted small">Every proposal is kept: waiting, decided, merged into a later one, or failed.</p>
          {list.length === 0 ? (
            <p className="empty">No proposals yet.</p>
          ) : (
            <Library proposals={list} onOpen={onOpen} />
          )}
          {opened && !shown && <p className="muted small">That proposal is not in the library list.</p>}
          {shown && shown.status !== "waiting" && (
            <div id="opened-proposal" className="opened-proposal">
              <div className="panel-head">
                <span className="muted small">Opened from the library</span>
                <button type="button" className="ghost" onClick={() => openProposal(null)}>
                  Close
                </button>
              </div>
              <ProposalView proposal={shown} rules={ruleMap} onOpen={onOpen} />
            </div>
          )}
        </section>
      </>
    );
  }

  return (
    <section className="panel console-section" aria-labelledby="proposals-title">
      <h2 id="proposals-title">Rule proposals</h2>
      <p className="note">
        The AI reads summaries of the data collected across worlds and the cases in memory, and proposes new rules,
        changed thresholds or rules to switch off. Code checks and backtests every change. A person approves, edits or
        rejects each one; a new rule can start in dry run.
      </p>
      {round.isError && (
        <p className="error" role="alert">
          Could not load the round status: {errorText(round.error)}
        </p>
      )}
      {round.data && <RoundPanel round={round.data} />}
      {body}
    </section>
  );
}
