import type { ReactNode } from "react";
import { ShowAllButton } from "@/components/fold/ShowAllButton";
import { type Fold, useFold } from "@/components/fold/use-fold";
import { useUnfoldToHash } from "@/components/fold/use-unfold-to-hash";
import type { UpdateRowData } from "@/lib/update-order";
import { EventCard, type UpdateFilm } from "./EventCard";
import { eventAnchorId } from "./labels";

/** One row as the list draws it: the event, whether a story is linked to it, and on an entity
 *  page the film it is about. */
export type UpdateListRow = UpdateRowData & { film?: UpdateFilm };

/**
 * A page's updates as one flat list (NEU-3085 D-1): no day or group headings, each row an
 * {@link EventCard} with its own date and source. The film page's Latest updates and an entity
 * page's Recent activity both draw it; each keeps its own section title, count, info button and,
 * on an entity page, paging.
 *
 * `rows` come in page order, newest first (`filmUpdatesInOrder`, `entityUpdatesInOrder`).
 *
 * **Folded** to the five newest rows when that hides three or more (NEU-3071 D-5, NEU-3070 D-6
 * to D-8), with "Show all N" under the list; `total` is the N, left out when the length is not
 * known yet. Every row is in the server-rendered HTML, the folded ones `hidden`. **A link to one
 * update opens the fold** and lands on it ({@link useUnfoldToHash}).
 *
 * `after` renders under the button, with the fold, for what depends on it: an entity page's
 * "Load more" shows only while every loaded row does.
 */
export function UpdateList({
  rows,
  total,
  after,
}: {
  rows: UpdateListRow[];
  total?: number;
  after?: (fold: Fold) => ReactNode;
}) {
  const fold = useFold(rows.length);
  useUnfoldToHash(fold, (anchor) => {
    const index = rows.findIndex(({ event }) => eventAnchorId(event.event_id) === anchor);
    return index === -1 ? undefined : index;
  });

  return (
    <>
      <ol id={fold.listId} className="space-y-4">
        {rows.map(({ event, newsBacked, film }, i) => (
          <li
            key={event.event_id}
            hidden={fold.isFolded(i)}
            className="border-l-2 border-border pl-3"
          >
            <EventCard event={event} newsBacked={newsBacked} film={film} />
          </li>
        ))}
      </ol>
      {fold.folds && (
        <ShowAllButton
          total={total}
          open={fold.open}
          controls={fold.listId}
          onToggle={fold.toggle}
        />
      )}
      {after?.(fold)}
    </>
  );
}
