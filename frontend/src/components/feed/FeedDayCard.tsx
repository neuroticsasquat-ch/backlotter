import { Link } from "react-router";
import type { FeedDayItem, FilmEvent } from "@/api/types";
import {
  RETRACTED_LABEL,
  confidenceLabel,
  eventAnchorId,
  eventTypeLabel,
} from "@/components/film/labels";
import { JustWatchAttribution } from "@/components/film/JustWatchAttribution";
import { filmParenthetical } from "@/lib/format";

const PILL =
  "inline-block rounded px-1.5 py-0.5 align-middle text-[10px] font-medium uppercase leading-none tracking-wide";

/** The confidence badge's colour. Only an unconfirmed event carries one (NEU-3074). */
const UNCONFIRMED_PILL = "bg-amber-100 text-amber-800";

/** One (film, day) row for the home feed: the film title + its parenthetical, linked to the
 *  film page. The parenthetical carries country, director, and year (NEU-1215) — country and
 *  director being what let a reader place an unfamiliar title without a page load, on a feed
 *  where 78% of films have no year at all. It is never empty: `filmParenthetical` falls back
 *  to the arc-stage label.
 *  Two row shapes, never both — a row with events lists each as a summary line, with source
 *  chips below it when it has any (a catalog row has none); a row that arrives with no events
 *  falls back to labelling the day's beats as badges inline after the title, so it can still
 *  be triaged without a page load (NEU-1212, a fallback since NEU-1467 — an older backend
 *  ships catalog rows empty). Those badges need `indent-0`: the link's `-indent-3` hanging
 *  indent inherits into them, and an inline-block re-applies it to its own first line, which
 *  paints the label outside its own pill (NEU-1214).
 *  Drawn whole under In the news; the other update groups draw its header and their own lines
 *  (`FilmGroupRows`). Zebra-striped within its group — the stripe restarts under each heading. */
export function FeedDayCard({ item }: { item: FeedDayItem }) {
  // A now_available beat's body names the providers a poll found the film on (D-28), so this row
  // is a surface where provider names render and TMDB's terms want JustWatch credited on it.
  // Keyed off `event_types` rather than the row's events, because the no-events fallback row has
  // only the badge set; once per row, whichever shape it takes. The row has no per-film watch
  // link to pass: the API carries none since the where-to-watch box went (NEU-1542).
  const showAttribution = item.event_types.includes("now_available");
  return (
    <div className={FEED_ROW}>
      <FeedRowTitle item={item}>
        {item.events.length === 0 &&
          item.event_types.length > 0 &&
          item.event_types.map((eventType) => (
            <span
              key={eventType}
              className="ml-2 inline-block indent-0 rounded bg-muted px-1.5 py-0.5 align-middle text-[10px] font-medium uppercase leading-none tracking-wide text-muted-foreground"
            >
              {eventTypeLabel(eventType)}
            </span>
          ))}
      </FeedRowTitle>
      <FeedEvents events={item.events} filmRef={item.film_ref} />
      {showAttribution && (
        <div className="mt-1 pl-3">
          <JustWatchAttribution />
        </div>
      )}
    </div>
  );
}

/** A feed row's container. Zebra-striped by `odd:` on its own parent, so the stripe restarts
 *  under every heading that opens a new list. */
export const FEED_ROW = "block rounded px-2 py-1.5 text-sm odd:bg-muted/40 hover:bg-muted";

/** A feed row's header: the film title and its parenthetical, linked to the film page.
 *  `children` render inside the link, after the parenthetical (the fallback beat badges). */
export function FeedRowTitle({
  item,
  children,
}: {
  item: FeedDayItem;
  children?: React.ReactNode;
}) {
  return (
    <Link
      to={`/film/${item.film_ref}`}
      className="block -indent-3 pl-3 font-medium text-foreground hover:text-foreground"
    >
      {item.film_title}
      <span className="font-normal text-muted-foreground"> ({filmParenthetical(item)})</span>
      {children}
    </Link>
  );
}

/** A feed row's event lines, or nothing for a row with none. `showBeat` is off under an update
 *  group's heading that already names the kind; `showConfidence` is off outside In the news, whose
 *  trust note speaks for the lines instead (D-6). */
export function FeedEvents({
  events,
  filmRef,
  showBeat = true,
  showConfidence = true,
}: {
  events: FilmEvent[];
  filmRef: string;
  showBeat?: boolean;
  showConfidence?: boolean;
}) {
  if (events.length === 0) return null;
  return (
    <div className="mt-1 space-y-1.5 pl-3">
      {events.map((event) => (
        <FeedEvent
          key={event.event_id}
          event={event}
          filmRef={filmRef}
          showBeat={showBeat}
          showConfidence={showConfidence}
        />
      ))}
    </div>
  );
}

/** One event line on a feed row. Carries the D-9 confidence badge when the event is
 *  unconfirmed (NEU-3074: a confirmed one carries none) and, on a
 *  superseded event, the D-2 "later retracted" marker — linked to the film page, since the
 *  retraction is a different day's card and so never on this row. No first-seen line: the feed
 *  is a publication log (ADR-0016), so its heading already says when this was published.
 *  `lead` renders after the pills and before the summary — an entity row's line opens with the
 *  film it is about (FB-3), which a film row's line never needs. */
export function FeedEvent({
  event,
  filmRef,
  showBeat,
  showConfidence,
  lead,
}: {
  event: FilmEvent;
  filmRef: string;
  showBeat: boolean;
  showConfidence: boolean;
  lead?: React.ReactNode;
}) {
  const unconfirmed = confidenceLabel(event.confidence) === "unconfirmed";
  return (
    <div>
      <p className="text-xs leading-relaxed text-foreground">
        {showBeat && (
          <span className={`mr-1 bg-muted text-muted-foreground ${PILL}`}>
            {eventTypeLabel(event.event_type)}
          </span>
        )}
        {showConfidence && unconfirmed && (
          <span className={`mr-1 ${UNCONFIRMED_PILL} ${PILL}`}>unconfirmed</span>
        )}
        {lead}
        {event.summary}
        {event.summary_edited ? (
          <span className={`ml-1 bg-muted text-muted-foreground ${PILL}`}>edited</span>
        ) : null}
        {event.status === "superseded" ? (
          event.superseded_by ? (
            <Link
              to={`/film/${filmRef}#${eventAnchorId(event.superseded_by)}`}
              className="ml-1 text-[11px] italic text-muted-foreground underline-offset-2 hover:underline"
            >
              {RETRACTED_LABEL}
            </Link>
          ) : (
            <span className="ml-1 text-[11px] italic text-muted-foreground">{RETRACTED_LABEL}</span>
          )
        ) : null}
      </p>
      <FeedEventSources sources={event.sources} />
    </div>
  );
}

function FeedEventSources({ sources }: { sources: FilmEvent["sources"] }) {
  if (sources.length === 0) {
    return null;
  }
  return (
    <div className="mt-1 flex flex-wrap items-center gap-1 text-[11px]">
      {sources.map((source, i) => (
        <a
          key={`${source.url}-${i}`}
          href={source.url}
          target="_blank"
          rel="noopener noreferrer nofollow"
          title={source.title}
          className="inline-flex cursor-pointer items-center gap-1 rounded-full border border-border px-2 py-0.5 text-muted-foreground transition-colors hover:border-blue-500 hover:bg-blue-500/10 hover:text-blue-400"
        >
          {source.source}
          <svg
            aria-hidden="true"
            viewBox="0 0 24 24"
            className="h-2.5 w-2.5"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d="M7 17 17 7" />
            <path d="M9 7h8v8" />
          </svg>
        </a>
      ))}
    </div>
  );
}
