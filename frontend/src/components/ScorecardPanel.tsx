import { useEffect, useState } from "react";
import { getJson } from "../api";
import { compact } from "../format";
import type { Rate, Scorecard } from "../types";

const REFRESH_MS = 5_000;
const NONE = "–";

function percent(rate: Rate): string {
  return rate.value === null ? NONE : `${Math.round(rate.value * 100)}%`;
}

function outOf(rate: Rate, what: string): string {
  return `${rate.hits} of ${rate.total} ${what}`;
}

// The server leaves recorded runs out of the time, since a replay takes no model time.
function timed(card: Scorecard): string {
  const basis = `${card.timed_cases} fraud case files, from the last scenario event`;
  if (!card.agent_modes.recorded) return basis;
  const note = "recorded runs are not timed";
  return card.timed_cases > 0 ? `${basis} · ${note}` : note;
}

type Tile = { label: string; value: string; basis: string };

function tiles(card: Scorecard): Tile[] {
  const seconds = card.median_seconds_to_case_file;
  const tokens = card.avg_tokens_per_case;
  const cost = card.avg_cost_per_case_usd;
  const price = cost === null ? "" : card.priced ? `$${cost.toFixed(4)} per case` : "$0, free tier";
  return [
    { label: "Rule recall", value: percent(card.rule_recall), basis: outOf(card.rule_recall, "fraud runs") },
    {
      label: "Rule precision, high flags",
      value: percent(card.high_flag_precision),
      basis: `${outOf(card.high_flag_precision, "high flags")} · all flags ${percent(card.rule_precision)}`,
    },
    {
      label: "Typology accuracy",
      value: percent(card.typology_accuracy),
      basis: outOf(card.typology_accuracy, "fraud case files"),
    },
    {
      label: "False alarms on look-alikes",
      value: percent(card.false_alarm_rate),
      basis: outOf(card.false_alarm_rate, "look-alike case files"),
    },
    {
      label: "First-pass validation",
      value: percent(card.first_pass_valid),
      basis: outOf(card.first_pass_valid, "case files submitted"),
    },
    {
      label: "Median time to case file",
      value: seconds === null ? NONE : `${Math.round(seconds)} s`,
      basis: timed(card),
    },
    {
      label: "Tokens per case",
      value: tokens === null ? NONE : compact(tokens),
      basis: [`${card.investigations} investigations`, price].filter(Boolean).join(" · "),
    },
  ];
}

const EMPTY: Scorecard = {
  fraud_runs: 0,
  look_alike_runs: 0,
  flags: 0,
  rule_recall: { hits: 0, total: 0, value: null },
  rule_precision: { hits: 0, total: 0, value: null },
  high_flag_precision: { hits: 0, total: 0, value: null },
  typology_accuracy: { hits: 0, total: 0, value: null },
  false_alarm_rate: { hits: 0, total: 0, value: null },
  first_pass_valid: { hits: 0, total: 0, value: null },
  median_seconds_to_case_file: null,
  timed_cases: 0,
  investigations: 0,
  avg_tokens_per_case: null,
  avg_cost_per_case_usd: null,
  priced: false,
  agent_modes: {},
};

// Live scores against the simulator's answers. Refreshed every few seconds; never announced.
export function ScorecardPanel() {
  const [card, setCard] = useState<Scorecard | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const load = () =>
      getJson<Scorecard>("/api/scorecard", controller.signal)
        .then(setCard)
        .catch(() => undefined); // keep the last scores; the next refresh tries again
    load();
    const timer = setInterval(load, REFRESH_MS);
    return () => {
      clearInterval(timer);
      controller.abort();
    };
  }, []);

  const shown = card ?? EMPTY;
  const runs = shown.fraud_runs + shown.look_alike_runs;
  const modes = Object.entries(shown.agent_modes)
    .map(([mode, count]) => `${count} ${mode}`)
    .join(", ");

  return (
    <section className="scorecard" aria-labelledby="scorecard-title">
      <div className="scorecard-head">
        <h2 id="scorecard-title">Scorecard</h2>
        <p className="muted">
          Rules and agent, scored against the simulator's ground truth
          {runs > 0
            ? ` · ${shown.fraud_runs} fraud and ${shown.look_alike_runs} look-alike scenarios`
            : ". No scenario has finished yet: scores appear as they end."}
          {modes && ` · investigations: ${modes}`}
        </p>
      </div>
      <dl className="tiles">
        {tiles(shown).map((tile) => (
          <div key={tile.label} className="tile">
            <dt>{tile.label}</dt>
            <dd className="tile-value">{tile.value}</dd>
            <dd className="tile-basis muted">{tile.basis}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
