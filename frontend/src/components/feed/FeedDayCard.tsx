import { Link } from "react-router";
import type { FeedDayItem, FilmEvent } from "@/api/types";
import {
  RETRACTED_LABEL,
  confidenceLabel,
  eventAnchorId,
  eventTypeLabel,
} from "@/components/film/labels";
import { JustWatchAttribution } from "@/components/film/JustWatchAttribution";
import { Pill } from "@/components/ui/pill";
import { filmParenthetical } from "@/lib/format";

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
 *  (`FilmGroupRows`). Zebra-striped within its group — the stripe restarts under each heading.
 *
 *  **The whole row is one link to the film** (NEU-3088 D-4), yet the title stays the only link
 *  element, so a screen reader hears the title and its parenthetical alone: `FeedRowTitle`'s
 *  link stretches its tap area over the row. The outlets and "later retracted" sit above it as
 *  targets of their own. */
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
            <Pill key={eventType} className="ml-2 indent-0">
              {eventTypeLabel(eventType)}
            </Pill>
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
 *  under every heading that opens a new list. `relative`, for the film row's stretched link
 *  (`FeedRowTitle`); a My feed entity row has none, and is not changed by it. */
export const FEED_ROW = "relative block rounded px-2 py-1.5 odd:bg-muted/40 hover:bg-muted";

/** Sits a target above a film row's stretched link, so a tap on it is its own. */
const ABOVE_ROW_LINK = "relative z-10";

/** A feed row's header: the film title and its parenthetical, linked to the film page.
 *  `children` render inside the link, after the parenthetical (the fallback beat badges).
 *
 *  The link's `::after` covers its row (NEU-3088 D-4), which must be `relative` (`FEED_ROW`), so
 *  a tap anywhere on the row opens the film; its focus ring is drawn on that cover too. */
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
      className="block -indent-3 pl-3 text-update leading-6 font-medium text-foreground after:absolute after:inset-0 after:rounded hover:text-foreground focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-ring"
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
      <p className="text-update text-foreground">
        {showBeat && <Pill className="mr-1">{eventTypeLabel(event.event_type)}</Pill>}
        {showConfidence && unconfirmed && (
          <Pill tone="unconfirmed" className="mr-1">
            unconfirmed
          </Pill>
        )}
        {lead}
        {event.summary}
        {event.summary_edited ? <Pill className="ml-1">edited</Pill> : null}
        {event.status === "superseded" ? (
          event.superseded_by ? (
            <Link
              to={`/film/${filmRef}#${eventAnchorId(event.superseded_by)}`}
              className={`${ABOVE_ROW_LINK} ml-1 text-xs italic text-muted-foreground underline-offset-2 hover:underline`}
            >
              {RETRACTED_LABEL}
            </Link>
          ) : (
            <span className="ml-1 text-xs italic text-muted-foreground">{RETRACTED_LABEL}</span>
          )
        ) : null}
      </p>
      <FeedEventSources sources={event.sources} />
    </div>
  );
}

/** An event's outlets, each a link to its story in a new tab. Each keeps its outline at 24 pixels
 *  and takes 4 more of tap area above and below (NEU-3088 D-6), since a near miss would now open
 *  the film. The `::after` that adds it is placed from inside the 1-pixel border, so it reaches
 *  5 pixels out. Wrapped lines sit 8 pixels apart, so no two areas overlap. */
function FeedEventSources({ sources }: { sources: FilmEvent["sources"] }) {
  if (sources.length === 0) {
    return null;
  }
  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-x-1 gap-y-2 text-xs">
      {sources.map((source, i) => (
        <a
          key={`${source.url}-${i}`}
          href={source.url}
          target="_blank"
          rel="noopener noreferrer nofollow"
          title={source.title}
          className={`${ABOVE_ROW_LINK} inline-flex h-6 cursor-pointer items-center gap-1 rounded-full border border-border px-2 text-muted-foreground transition-colors after:absolute after:-inset-x-px after:-inset-y-[5px] hover:border-blue-500 hover:bg-blue-500/10 hover:text-blue-400`}
        >
          {source.source}
          <svg
            aria-hidden="true"
            viewBox="0 0 24 24"
            className="h-3 w-3"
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
