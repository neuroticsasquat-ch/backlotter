import type { ReactNode } from "react";
import type { FeedDayItem } from "@/api/types";
import {
  type FeedUpdateGroup,
  type FilmGroupLayout,
  groupByDay,
  layoutFeedDay,
  rowKey,
  showsBeat,
  showsConfidence,
} from "@/lib/feed-groups";
import { FEED_ROW, FeedDayCard, FeedEvents, FeedRowTitle } from "@/components/feed/FeedDayCard";
import { FeedDayPosters } from "@/components/feed/FeedDayPosters";
import { SmallerRolesLine } from "@/components/feed/SmallerRolesLine";
import { UpdateGroupList } from "@/components/feed/UpdateGroupList";
import { JustWatchAttribution } from "@/components/film/JustWatchAttribution";
import { ShowAllButton } from "@/components/fold/ShowAllButton";
import { useFold } from "@/components/fold/use-fold";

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
 *
 * Each group but In the news **folds** to its first five films (NEU-3084): `FeedUpdateGroupFold`
 * holds one group's fold, keyed under its day and its group, so an open group stays open when
 * "View more" adds days.
 *
 * The newest loaded day with a Cast and crew changes group carries the {@link SmallerRolesLine}
 * under that group, and no other day does (NEU-3087, UX-21). Days come newest first, and "View
 * more" only adds older ones, so the line never moves once it is drawn.
 */
export function FeedDayGroups({ items }: { items: FeedDayItem[] }) {
  const days = groupByDay(items).map((group) => ({ group, day: layoutFeedDay(group.items) }));
  const smallerRolesDay = days.find(({ day }) =>
    day.blocks.some((block) => block.groups.some((g) => g.key === "cast_crew")),
  )?.group.dayKey;
  return (
    <div className="mt-6 space-y-8">
      {days.map(({ group, day }) => {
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
                    <FeedUpdateGroupFold
                      key={updateGroup.key}
                      group={updateGroup}
                      dayHeading={group.heading}
                      after={
                        updateGroup.key === "cast_crew" && group.dayKey === smallerRolesDay ? (
                          <SmallerRolesLine />
                        ) : undefined
                      }
                    />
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
 * One update group of an All updates day, folded to the rows its layout shows (`shown`, NEU-3084
 * D-1). Every row is rendered and the folded ones are marked `hidden` (D-5), so the server
 * render holds them all and the first client paint matches it. Its button names the group and
 * the day to screen readers (D-8): a page of three days can hold six of them. `after` sits below
 * the rows and the button, inside the group.
 */
function FeedUpdateGroupFold({
  group,
  dayHeading,
  after,
}: {
  group: FilmGroupLayout;
  dayHeading: string;
  after?: ReactNode;
}) {
  const total = group.rows.length;
  const fold = useFold(total, group.shown);
  return (
    <UpdateGroupList group={group} headingAs="h3">
      <FilmGroupRows group={group} id={fold.listId} isFolded={fold.isFolded} />
      {fold.folds && (
        <ShowAllButton
          total={total}
          open={fold.open}
          controls={fold.listId}
          onToggle={fold.toggle}
          listName={`${group.label}, ${dayHeading}`}
        />
      )}
      {after}
    </UpdateGroupList>
  );
}

/**
 * One update group's film rows, in an element of their own: it is what a fold's button names in
 * `aria-controls`, and it starts the zebra stripe at the first row whatever sits above it. Under
 * In the news, the whole `FeedDayCard`: both pills on every
 * line, and its own JustWatch credit. Elsewhere, a `FeedDayCard` header without its badges, then
 * only this group's lines, with no confidence badge and no beat pill except under Other updates,
 * whose heading names nothing (D-6). A row whose lines name providers (`now_available`) credits
 * JustWatch on the row itself, where the reader sees the providers (D-8); a no-events fallback
 * row names none, so it carries no credit.
 *
 * `isFolded(i)` hides row `i`. In the news never folds, so its cards take none.
 */
export function FilmGroupRows({
  group,
  id,
  isFolded = () => false,
}: {
  group: FeedUpdateGroup;
  id?: string;
  isFolded?: (index: number) => boolean;
}) {
  if (group.key === "news") {
    return (
      <div id={id}>
        {group.rows.map(({ item }) => (
          <FeedDayCard key={rowKey(item)} item={item} />
        ))}
      </div>
    );
  }
  return (
    <div id={id}>
      {group.rows.map(({ item, events }, i) => (
        <div key={rowKey(item)} className={FEED_ROW} hidden={isFolded(i)}>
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
      ))}
    </div>
  );
}

/** The "View more" control both paginated feeds share. Manual by design — never an infinite
 *  scroll — so the footer stays reachable. Renders nothing when there is no next page. A main
 *  target: 44 pixels tall below `md`, today's 36 above (NEU-3088 D-7). */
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
        className="min-h-11 rounded-md border border-border px-4 py-2 text-sm md:min-h-0 font-medium text-foreground transition-colors hover:bg-muted disabled:opacity-50"
      >
        {loading ? "Loading…" : "View more"}
      </button>
    </div>
  );
}
