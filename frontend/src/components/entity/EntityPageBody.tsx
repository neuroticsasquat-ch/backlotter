import type { ReactNode } from "react";
import type { EntityEventsPage, FilmRow } from "@/api/types";
import type { EntityEventsKind } from "@/api/public";
import { EntityActivitySection } from "./EntityActivity";
import { EntityFilmSection } from "./EntityFilmRow";
import { splitUndated } from "@/lib/entity-page";

/** The one line a page with no films and no activity shows in place of every section (NEU-3070
 *  D-9). */
export const ENTITY_PAGE_EMPTY = "No upcoming or recent films. Follow to hear when one is added.";

/** How many films each list shows while folded (NEU-3070 D-1). */
const UPCOMING_LIMIT = 5;
const RECENT_LIMIT = 3;
const UNDATED_LIMIT = 5;

/**
 * Everything under a person's, a studio's or a franchise's header (NEU-3070), in one order for all
 * three:
 *
 * 1. **Recent activity**, the reason to come back, so it comes first;
 * 2. **Upcoming**: films whose row shows a date today or later, soonest first;
 * 3. **Recently released**: films whose date has passed, newest first;
 * 4. **No release date yet**: furthest along first, each row giving its stage.
 *
 * Every list folds by the shipped rule (`foldShown`), and an empty one does not show. Between
 * them the film lists are exactly what a follow can reach (D-46), which is why the page shows
 * no back catalogue. The API files each film in `upcoming` or `recent` by the date its row shows
 * and sorts the undated ones last in `upcoming`, where this splits them off.
 *
 * The three pages differ only in their rows, bare for a studio and a franchise and with credits
 * for a person: `filmOf` reaches an item's film and `renderRow` draws it. The page keys this on
 * the entity, so a move to another one starts every list folded.
 */
export function EntityPageBody<T>({
  kind,
  entityRef,
  activity,
  upcoming,
  recent,
  filmOf,
  renderRow,
}: {
  kind: EntityEventsKind;
  entityRef: string;
  activity: EntityEventsPage;
  upcoming: T[];
  recent: T[];
  filmOf: (item: T) => FilmRow;
  renderRow: (item: T, hidden: boolean) => ReactNode;
}) {
  const { dated, undated } = splitUndated(upcoming, filmOf);

  if (activity.items.length === 0 && upcoming.length === 0 && recent.length === 0) {
    return <p className="mt-8 text-sm text-muted-foreground">{ENTITY_PAGE_EMPTY}</p>;
  }

  return (
    <>
      <EntityActivitySection kind={kind} entityRef={entityRef} initial={activity} />
      <EntityFilmSection
        heading="Upcoming"
        items={dated}
        limit={UPCOMING_LIMIT}
        renderRow={renderRow}
      />
      <EntityFilmSection
        heading="Recently released"
        items={recent}
        limit={RECENT_LIMIT}
        renderRow={renderRow}
      />
      <EntityFilmSection
        heading="No release date yet"
        items={undated}
        limit={UNDATED_LIMIT}
        renderRow={renderRow}
      />
    </>
  );
}
