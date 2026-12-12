import { clockTime, describe } from "../format";
import type { PlatformEvent } from "../types";

type Props = {
  events: PlatformEvent[];
  held: number;
  paused: boolean;
  highlighted: string | null;
  onPause: () => void;
  onResume: () => void;
};

// The feed changes several times a second, so it is not announced to screen readers
// (aria-live off); a paused feed can be read at leisure.
export function EventFeed({ events, held, paused, highlighted, onPause, onResume }: Props) {
  return (
    <section className="panel feed" aria-labelledby="feed-title">
      <div className="panel-head">
        <h2 id="feed-title">Event feed</h2>
        <button type="button" className="ghost" onClick={paused ? onResume : onPause} aria-pressed={paused}>
          {paused ? (held > 0 ? `Resume (${held} new)` : "Resume") : "Pause"}
        </button>
      </div>
      {events.length === 0 ? (
        <p className="empty">Waiting for activity…</p>
      ) : (
        <ol className="feed-list" aria-live="off">
          {events.map((event) => (
            <li
              key={event.event_id}
              className={`feed-row type-${event.type}${event.event_id === highlighted ? " highlighted" : ""}`}
              data-event-id={event.event_id}
            >
              <time className="mono muted" dateTime={event.occurred_at}>
                {clockTime(event.occurred_at)}
              </time>
              <span className="mono account">{event.account_id}</span>
              <span className="what">{describe(event)}</span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
