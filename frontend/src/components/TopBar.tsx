import type { Connection, PriceLine } from "../live";
import { agentLabel, PRICE_LABELS, quote } from "../format";
import type { WorldStatus } from "../types";

// A symbol with no tick for this long is shown as stale rather than as a current price.
export const STALE_AFTER_MS = 10_000;

const CONNECTION_LABELS: Record<Connection, string> = {
  connecting: "Connecting…",
  open: "Stream live",
  reconnecting: "Reconnecting…",
};

type Props = {
  status: WorldStatus | null;
  prices: Record<string, PriceLine>;
  connection: Connection;
  now: number;
};

function Ticker({ prices, symbols, now }: { prices: Record<string, PriceLine>; symbols: string[]; now: number }) {
  const shown = symbols.length > 0 ? symbols : Object.keys(prices).sort();
  return (
    <ul className="ticker" aria-label="Prices">
      {shown.map((symbol) => {
        const line = prices[symbol];
        if (!line) return null;
        const stale = now - line.receivedAt > STALE_AFTER_MS;
        const move =
          line.previous === null || line.previous === line.tick.quote
            ? "flat"
            : line.tick.quote > line.previous
              ? "up"
              : "down";
        return (
          <li key={symbol} className={`quote move-${move}${stale ? " stale" : ""}`}>
            <span className="symbol">{symbol}</span>
            <span className="price mono">{quote(line.tick)}</span>
            <span className="visually-hidden">{move === "flat" ? "unchanged" : move}</span>
            {line.tick.source === "simulated" && <span className="tag">simulated</span>}
            {stale && <span className="tag">stale</span>}
          </li>
        );
      })}
    </ul>
  );
}

export function TopBar({ status, prices, connection, now }: Props) {
  const source = status?.price_source ?? "none";
  return (
    <header className="topbar">
      <h1>Casefile</h1>
      <Ticker prices={prices} symbols={status?.symbols ?? []} now={now} />
      <div className="indicators">
        <span className={`pill prices-${source}`} data-testid="price-source">
          {PRICE_LABELS[source]}
        </span>
        {status && (
          <span className="pill mono" title="Events stored per second, over the last ten seconds">
            {status.events_per_second.toFixed(1)} events/s
          </span>
        )}
        {status && (
          <span
            className={`pill agent-${status.agent}`}
            data-testid="agent-mode"
            title={
              status.live_budget_left !== null
                ? `${status.live_budget_left} live investigations left today`
                : undefined
            }
          >
            {agentLabel(status)}
          </span>
        )}
        <span className={`pill connection-${connection}`} role="status">
          {CONNECTION_LABELS[connection]}
        </span>
        <a className="pill console-link" href="/console" title="Settings, playbooks, lesson drafts, memory and the change log">
          Console
        </a>
      </div>
    </header>
  );
}
