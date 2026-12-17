import type { FeedDayItem } from "@/api/types";
import {
  type BlockLayout,
  type GroupLayout,
  groupByDay,
  layoutTimelineDay,
  showsBeat,
  showsConfidence,
} from "@/lib/feed-groups";
import { EntityRow } from "@/components/feed/EntityRow";
import { FilmGroupRows } from "@/components/feed/FeedDayGroups";
import { FeedDayPosters } from "@/components/feed/FeedDayPosters";
import { UpdateGroupList } from "@/components/feed/UpdateGroupList";

// Space before every follow block after the first, wider than a group's: a block heading opens
// a new kind of follow, not one more half of the same one.
const BLOCK_BREAK = "[&:not(:first-child)]:mt-8";

/**
 * The signed-in timeline's day-by-day body (FB-1, FB-8). A day reads as the feed's does — the
 * heading, then one poster strip over everything that day — and is then laid out by the kind of
 * follow that delivered its rows: Films, People, Studios, Franchises, in that order, each block
 * holding the feed's update groups (D-4). A block with nothing that day renders nothing; the Films
 * heading renders whenever Films has rows, even alone, so every day reads the same.
 *
 * The feed keeps `FeedDayGroups`. The two used to share it, and the Films block still renders
 * exactly what it renders for a day. A row without `via` — every row, from a backend older than
 * the field — is a title row (FB-9), so against that backend this is today's layout under one
 * Films heading.
 *
 * Each day is `layoutTimelineDay`'s, and the strip and the blocks render that same layout, so the
 * strip reads in the blocks' order (NEU-1533): a Films-block film's poster leads a People-block
 * one's, whichever group either sits in.
 *
 * A card that reached the reader two ways is in both blocks (FB-5): rows are keyed by reach
 * (`rowKey`), never by film alone.
 */
export function TimelineDayGroups({ items }: { items: FeedDayItem[] }) {
  return (
    <div className="mt-6 space-y-8">
      {groupByDay(items).map((day) => {
        const layout = layoutTimelineDay(day.items);
        return (
          <section key={day.dayKey}>
            <h2 className="text-sm font-medium text-muted-foreground">
              <time dateTime={day.dayKey}>{day.heading}</time>
            </h2>
            <div className="mt-2 flex flex-col gap-3 border-l-2 border-border pl-3">
              {/* Every block's films, each at its first appearance: a film two follows reached
                  has one poster, and an entity-only day still gets its strip (FB-7). */}
              <FeedDayPosters day={layout} />
              <div className="min-w-0 flex-1">
                {layout.blocks.map((block) => (
                  <FollowBlock key={block.key} block={block} />
                ))}
              </div>
            </div>
          </section>
        );
      })}
    </div>
  );
}

/** One follow block: its h3, then its update groups as h4s — only those with rows, which is all
 *  the layout holds (NEU-1467). */
function FollowBlock({ block }: { block: BlockLayout }) {
  return (
    <div className={BLOCK_BREAK}>
      <h3 className="mb-2 text-base font-semibold text-foreground">{block.label}</h3>
      <div>
        {block.groups.map((group) => (
          <UpdateGroupList key={group.key} group={group} headingAs="h4">
            <GroupRows group={group} />
          </UpdateGroupList>
        ))}
      </div>
    </div>
  );
}

/** A group's rows, whole: My feed never folds (NEU-3084 D-4). Films render as the feed's do;
 *  an entity block renders one `EntityRow` per entity, its pills by the same rule (D-6): both
 *  under In the news, the beat pill alone under Other updates, neither elsewhere. Both sit in an
 *  element of their own, as the feed's do, so the two stripe alike. */
function GroupRows({ group }: { group: GroupLayout }) {
  if (group.kind === "films") return <FilmGroupRows group={group} />;
  return (
    <div>
      {group.rows.map((row) => (
        <EntityRow
          key={row.key}
          row={row}
          showBeat={showsBeat(group.key)}
          showConfidence={showsConfidence(group.key)}
        />
      ))}
    </div>
  );
}
