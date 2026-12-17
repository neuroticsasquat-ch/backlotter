import { useEffect, useId, useRef } from "react";
import { useLocation } from "react-router";
import type { FilmDayGroup, FilmEvent } from "@/api/types";
import { ShowAllButton } from "@/components/fold/ShowAllButton";
import { useFold } from "@/components/fold/use-fold";
import { NOT_YET_REPORTED_LABEL, SECTION_SPLIT_EXPLAINER, eventAnchorId } from "./labels";
import { SectionHeading } from "./SectionHeading";
import { EventCard } from "./EventCard";

// The filled heading bar is the divider; this is only the space before the second section.
const SECTION_BREAK = "[&:not(:first-child)]:mt-6";

/** One update in page order: `index` counts from the newest, across days and sections. */
type Placed = { event: FilmEvent; index: number };

/** A day's two lists as the page shows them. The API sends each oldest first; the page reads
 *  newest first within a day as it does across days (D-7), so it reverses them, and the API
 *  does not change. */
type PlacedDay = { group: FilmDayGroup; news: Placed[]; tmdb: Placed[] };

/** Numbers every update in page order: newest day first, In the news before Not yet reported,
 *  newest first within each. The fold counts these, not days (D-7). */
function placeUpdates(dayGroups: FilmDayGroup[]): { days: PlacedDay[]; total: number } {
  let index = 0;
  const place = (events: FilmEvent[]) =>
    [...events].reverse().map((event) => ({ event, index: index++ }));
  const days = dayGroups.map((group) => {
    const news = place(group.news_events);
    const tmdb = place(group.tmdb_events);
    return { group, news, tmdb };
  });
  return { days, total: index };
}

/** `day` is the group's heading date, handed to each card for its first-seen disclosure. */
function EventList({
  events,
  day,
  isFolded,
  showConfidence = true,
}: {
  events: Placed[];
  day: string;
  isFolded: (i: number) => boolean;
  showConfidence?: boolean;
}) {
  return (
    <ol className="mt-2 space-y-4">
      {events.map(({ event, index }) => (
        <li
          key={`${event.event_type}-${event.created_at}-${index}`}
          hidden={isFolded(index)}
          className="border-l-2 border-border pl-3"
        >
          <EventCard event={event} day={day} showConfidence={showConfidence} />
        </li>
      ))}
    </ol>
  );
}

/** The element id a URL hash names, or null. A hash that is not valid percent-encoding names
 *  nothing, rather than throwing out of the effect and taking the page down with it. */
function anchorOf(hash: string): string | null {
  try {
    return decodeURIComponent(hash.slice(1)) || null;
  } catch {
    return null;
  }
}

/** A heading over updates that are all folded is folded with them. */
const allFolded = (events: Placed[], isFolded: (i: number) => boolean) =>
  events.every(({ index }) => isFolded(index));

/** The film page's Latest updates: an open section with its count in the heading (D-7), folded
 *  to the five newest updates when that hides three or more (D-5). Every update is in the
 *  server-rendered HTML; the folded ones are marked `hidden` (D-6). A film with no updates gets
 *  no section at all (D-9).
 *
 *  **A link to one update opens the fold** (D-8). Any `#event-<id>` that names a folded update
 *  opens the list, then scrolls to it: on a first load, on a move from the feed, and from a
 *  "later retracted" marker on this page. The fold is never worked out from the hash during
 *  render: the server never sees the hash, so the first paint would not match it (UX-5). And
 *  React Router's own scroll to the hash cannot reach a hidden row, so the scroll is done here,
 *  once the row is shown. It runs on every navigation, not only when the hash changes, so the
 *  same link followed again after "Show fewer" opens the list again. A hash for an update that
 *  is shown, or that is not on the page, leaves the fold alone.
 *
 *  The page keys this on the film, so a move to another film starts folded. */
export function EventTimeline({ dayGroups }: { dayGroups: FilmDayGroup[] }) {
  const headingId = useId();
  const location = useLocation();
  const { days, total } = placeUpdates(dayGroups);
  const fold = useFold(total);
  // The update to land on once the fold has opened and its row is shown.
  const scrollTo = useRef<string | null>(null);

  const { beyondFold, open, setOpen } = fold;
  // `location` is the trigger: each navigation is a new object, the same hash included.
  useEffect(() => {
    const anchor = anchorOf(location.hash);
    if (!anchor || open) return;
    const target = days
      .flatMap((d) => [...d.news, ...d.tmdb])
      .find(({ event }) => eventAnchorId(event.event_id) === anchor);
    if (!target || !beyondFold(target.index)) return;
    scrollTo.current = anchor;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- syncing the fold to the URL's hash, which only the browser knows
    setOpen(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- runs per navigation; the rest is read as it stands then
  }, [location]);

  useEffect(() => {
    if (!open || !scrollTo.current) return;
    document.getElementById(scrollTo.current)?.scrollIntoView();
    scrollTo.current = null;
  }, [open]);

  if (total === 0) return null;

  return (
    <section aria-labelledby={headingId} className="border-t border-border pb-4">
      <div className="flex items-baseline gap-2 py-3">
        <h2 id={headingId} className="text-lg font-semibold text-foreground">
          Latest updates
        </h2>
        <span className="text-sm font-normal text-muted-foreground">({total})</span>
      </div>
      <div className="space-y-6">
        <p className="text-sm text-muted-foreground">{SECTION_SPLIT_EXPLAINER}</p>
        <div id={fold.listId} className="space-y-6">
          {days.map(({ group, news, tmdb }) => (
            <section key={group.day} hidden={allFolded([...news, ...tmdb], fold.isFolded)}>
              <h3 className="text-sm font-medium text-muted-foreground">
                <time dateTime={group.day}>{group.heading}</time>
              </h3>
              <div className="mt-2 space-y-0">
                {news.length > 0 && (
                  <div className={SECTION_BREAK} hidden={allFolded(news, fold.isFolded)}>
                    <SectionHeading as="h4" label="In the news" />
                    <EventList events={news} day={group.day} isFolded={fold.isFolded} />
                  </div>
                )}
                {tmdb.length > 0 && (
                  <div className={SECTION_BREAK} hidden={allFolded(tmdb, fold.isFolded)}>
                    <SectionHeading as="h4" label={NOT_YET_REPORTED_LABEL} />
                    <EventList
                      events={tmdb}
                      day={group.day}
                      isFolded={fold.isFolded}
                      showConfidence={false}
                    />
                  </div>
                )}
              </div>
            </section>
          ))}
        </div>
      </div>
      {fold.folds && (
        <ShowAllButton
          total={total}
          open={fold.open}
          controls={fold.listId}
          onToggle={fold.toggle}
        />
      )}
    </section>
  );
}
