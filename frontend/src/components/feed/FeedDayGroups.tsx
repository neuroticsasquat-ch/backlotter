import type { FeedDayItem } from "@/api/types";
import {
  type FeedUpdateGroup,
  groupByDay,
  layoutFeedDay,
  rowKey,
  showsBeat,
  showsConfidence,
} from "@/lib/feed-groups";
import { FEED_ROW, FeedDayCard, FeedEvents, FeedRowTitle } from "@/components/feed/FeedDayCard";
import { FeedDayPosters } from "@/components/feed/FeedDayPosters";
import { UpdateGroupList } from "@/components/feed/UpdateGroupList";
import { JustWatchAttribution } from "@/components/film/JustWatchAttribution";

/**
 * The day-by-day body of a grouped feed: one section per day, its update groups under a strip
 * of that day's posters (NEU-3082). Every group is one row per film; In the news's rows are the
 * whole `FeedDayCard`, the others' hold only that group's lines.
 *
 * Each day is `layoutFeedDay`'s one Films block, whose heading the feed does not draw. The strip
 * and the groups render that same layout, so the strip reads in the groups' order
 * (NEU-1533). The global feed's alone: the signed-in timeline renders the same DTO but lays each
 * day out by follow block, through `TimelineDayGroups` (FB-8); it borrows `FilmGroupRows` from
 * here.
 */
export function FeedDayGroups({ items }: { items: FeedDayItem[] }) {
  const groups = groupByDay(items);
  return (
    <div className="mt-6 space-y-8">
      {groups.map((group) => {
        const day = layoutFeedDay(group.items);
        return (
          <section key={group.dayKey}>
            <h2 className="text-sm font-medium text-muted-foreground">
              <time dateTime={group.dayKey}>{group.heading}</time>
            </h2>
            <div className="mt-2 flex flex-col gap-3 border-l-2 border-border pl-3">
              {/* One strip per day, not per group — it anchors the date. Above the list at
                  every width: beside it, a poster lined up with whatever row happened to sit
                  next to it and read as a label for an unrelated film. */}
              <FeedDayPosters day={day} />
              <div className="min-w-0 flex-1">
                {/* The layout holds only groups with rows — an empty one is silence, never a
                    placeholder line (NEU-1467). */}
                {day.blocks.flatMap((block) =>
                  block.groups.map((updateGroup) => (
                    <UpdateGroupList key={updateGroup.key} group={updateGroup} headingAs="h3">
                      <FilmGroupRows group={updateGroup} />
                    </UpdateGroupList>
                  )),
                )}
              </div>
            </div>
          </section>
        );
      })}
    </div>
  );
}

/**
 * One update group's film rows. Under In the news, the whole `FeedDayCard`: both pills on every
 * line, and its own JustWatch credit. Elsewhere, a `FeedDayCard` header without its badges, then
 * only this group's lines, with no confidence badge and no beat pill except under Other updates,
 * whose heading names nothing (D-6). A row whose lines name providers (`now_available`) credits
 * JustWatch on the row itself, where the reader sees the providers (D-8); a no-events fallback
 * row names none, so it carries no credit.
 */
export function FilmGroupRows({ group }: { group: FeedUpdateGroup }) {
  if (group.key === "news") {
    return group.rows.map(({ item }) => <FeedDayCard key={rowKey(item)} item={item} />);
  }
  return group.rows.map(({ item, events }) => (
    <div key={rowKey(item)} className={FEED_ROW}>
      <FeedRowTitle item={item} />
      <FeedEvents
        events={events}
        filmRef={item.film_ref}
        showBeat={showsBeat(group.key)}
        showConfidence={showsConfidence(group.key)}
      />
      {events.some((event) => event.event_type === "now_available") && (
        <div className="mt-1 pl-3">
          <JustWatchAttribution />
        </div>
      )}
    </div>
  ));
}

/** The "View more" control both paginated feeds share. Manual by design — never an infinite
 *  scroll — so the footer stays reachable. Renders nothing when there is no next page. */
export function ViewMoreButton({
  hasMore,
  loading,
  onClick,
}: {
  hasMore: boolean;
  loading: boolean;
  onClick: () => void;
}) {
  if (!hasMore) return null;
  return (
    <div className="mt-8 text-center">
      <button
        type="button"
        onClick={onClick}
        disabled={loading}
        className="rounded-md border border-border px-4 py-2 text-sm font-medium text-foreground transition-colors hover:bg-muted disabled:opacity-50"
      >
        {loading ? "Loading…" : "View more"}
      </button>
    </div>
  );
}
