import { useId } from "react";
import type { FilmDayGroup, FilmEvent } from "@/api/types";
import { UpdateGroupList } from "@/components/feed/UpdateGroupList";
import { UpdateSourcesInfo } from "@/components/feed/UpdateSourcesInfo";
import { ShowAllButton } from "@/components/fold/ShowAllButton";
import { useFold } from "@/components/fold/use-fold";
import { useUnfoldToHash } from "@/components/fold/use-unfold-to-hash";
import {
  type UpdateGroupHeading,
  groupCardsByUpdateGroup,
  showsBeat,
  showsConfidence,
} from "@/lib/feed-groups";
import { eventAnchorId } from "./labels";
import { EventCard } from "./EventCard";

/** One update in page order: `index` counts from the newest, across days and groups. */
type Placed = { event: FilmEvent; index: number };

/** One update group of a day, its updates numbered in page order. */
type PlacedGroup = UpdateGroupHeading & { events: Placed[] };

/** A day as the page shows it: its update groups in their fixed order (NEU-3082, D-5). The API
 *  sends each list oldest first; the page reads newest first within a day as it does across
 *  days (NEU-3071 D-7), so it reverses them, and the API does not change. */
type PlacedDay = { group: FilmDayGroup; groups: PlacedGroup[] };

/** Numbers every update in page order: newest day first, then update group by update group,
 *  newest first within each. The fold counts these, not days (NEU-3071 D-7). */
function placeUpdates(dayGroups: FilmDayGroup[]): { days: PlacedDay[]; total: number } {
  let index = 0;
  const days = dayGroups.map((group) => ({
    group,
    groups: groupCardsByUpdateGroup(
      [...group.news_events].reverse(),
      [...group.tmdb_events].reverse(),
    ).map(({ events, ...heading }) => ({
      ...heading,
      events: events.map((event) => ({ event, index: index++ })),
    })),
  }));
  return { days, total: index };
}

/** One update group's cards. `day` is the group's heading date, handed to each card for its
 *  first-seen disclosure. Pills follow the group (NEU-3082 D-6). */
function EventList({
  events,
  day,
  isFolded,
  group,
}: {
  events: Placed[];
  day: string;
  isFolded: (i: number) => boolean;
  group: PlacedGroup["key"];
}) {
  return (
    <ol className="mt-2 space-y-4">
      {events.map(({ event, index }) => (
        <li
          key={`${event.event_type}-${event.created_at}-${index}`}
          hidden={isFolded(index)}
          className="border-l-2 border-border pl-3"
        >
          <EventCard
            event={event}
            day={day}
            showBeat={showsBeat(group)}
            showConfidence={showsConfidence(group)}
          />
        </li>
      ))}
    </ol>
  );
}

/** A heading over updates that are all folded is folded with them. */
const allFolded = (events: Placed[], isFolded: (i: number) => boolean) =>
  events.every(({ index }) => isFolded(index));

/** The film page's Latest updates: an open section with its count in the heading (D-7), folded
 *  to the five newest updates when that hides three or more (D-5). Every update is in the
 *  server-rendered HTML; the folded ones are marked `hidden` (D-6). A film with no updates gets
 *  no section at all (D-9). Each day is laid out in update groups, as the feed lays a day out
 *  (NEU-3082, D-5): `news_events` are In the news, and each of `tmdb_events` is in the group its
 *  type picks.
 *
 *  **A link to one update opens the fold** (D-8). Any `#event-<id>` that names a folded update
 *  opens the list, then scrolls to it: on a first load, on a move from the feed, and from a
 *  "later retracted" marker on this page ({@link useUnfoldToHash}, which the entity pages'
 *  Recent activity shares).
 *
 *  The page keys this on the film, so a move to another film starts folded. */
export function EventTimeline({ dayGroups }: { dayGroups: FilmDayGroup[] }) {
  const headingId = useId();
  const { days, total } = placeUpdates(dayGroups);
  const fold = useFold(total);
  useUnfoldToHash(
    fold,
    (anchor) =>
      days
        .flatMap((d) => d.groups.flatMap((g) => g.events))
        .find(({ event }) => eventAnchorId(event.event_id) === anchor)?.index,
  );

  if (total === 0) return null;

  return (
    <section aria-labelledby={headingId} className="border-t border-border pb-4">
      <div className="flex items-baseline gap-2 py-3">
        <h2 id={headingId} className="text-lg font-semibold text-foreground">
          Latest updates
        </h2>
        <span className="text-sm font-normal text-muted-foreground">({total})</span>
        {/* After the count, outside the heading so its name stays "Latest updates" (NEU-3086). */}
        <UpdateSourcesInfo />
      </div>
      <div id={fold.listId} className="space-y-6">
        {days.map(({ group, groups }) => (
          <section
            key={group.day}
            hidden={allFolded(
              groups.flatMap((g) => g.events),
              fold.isFolded,
            )}
          >
            <h3 className="text-sm font-medium text-muted-foreground">
              <time dateTime={group.day}>{group.heading}</time>
            </h3>
            <div className="mt-2 space-y-0">
              {groups.map((updateGroup) => (
                <UpdateGroupList
                  key={updateGroup.key}
                  group={updateGroup}
                  headingAs="h4"
                  hidden={allFolded(updateGroup.events, fold.isFolded)}
                >
                  <EventList
                    events={updateGroup.events}
                    day={group.day}
                    isFolded={fold.isFolded}
                    group={updateGroup.key}
                  />
                </UpdateGroupList>
              ))}
            </div>
          </section>
        ))}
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
