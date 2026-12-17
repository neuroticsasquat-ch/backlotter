import type { UpdateGroupHeading } from "@/lib/feed-groups";
import { SectionHeading } from "@/components/film/SectionHeading";

// Space before every group after the first. The filled heading bar is the divider itself, so a
// rule above it would only draw a second line.
const GROUP_BREAK = "[&:not(:first-child)]:mt-6";

/**
 * One update group of a day (NEU-3082): its heading, its trust note, then its rows. The caller
 * draws the rows, and on All updates folds them to five films under a "Show all N" button
 * (NEU-3084); this never closes a group's heading. Every surface draws a group through this — All updates, My feed, the film page and an
 * entity page's Recent activity — so the heading and note read the same everywhere (D-1, D-3).
 *
 * The heading level is the caller's: an h3 under the feed's day, an h4 under My feed's follow
 * block (FB-1), under a film page's day and under a day of an entity page's Recent activity,
 * where the day is the h3 (NEU-3051). The note is a paragraph after the heading, never part of
 * it, so the heading reads as the group's name alone. Only a group with rows reaches it — the
 * layout leaves an empty one out, so there is no "None today" (NEU-1467). The heading carries no
 * count: a film can sit in two groups, so a count of rows would not be a count of films. Where a
 * group folds, its count is on the button, which counts that group's rows only (NEU-3084 D-1).
 */
export function UpdateGroupList({
  group,
  headingAs,
  hidden,
  children,
}: {
  group: Pick<UpdateGroupHeading, "label" | "note">;
  headingAs: "h3" | "h4";
  /** Folded away with every row under it (the film page's fold, NEU-3071). */
  hidden?: boolean;
  children: React.ReactNode;
}) {
  return (
    <div className={GROUP_BREAK} hidden={hidden}>
      <SectionHeading as={headingAs} label={group.label} />
      {group.note && <p className="mb-1.5 px-2 text-xs text-muted-foreground">{group.note}</p>}
      {children}
    </div>
  );
}
