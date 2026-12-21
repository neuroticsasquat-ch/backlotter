import { useState } from "react";
import type { EntityEvent, EntityEventsPage } from "@/api/types";
import { ENTITY_EVENTS_PAGE_SIZE, getEntityEvents, type EntityEventsKind } from "@/api/public";
import { LINKED_OUTLET_LABEL, UpdateSourcesInfo } from "@/components/feed/UpdateSourcesInfo";
import type { UpdateFilm } from "@/components/film/EventCard";
import { type UpdateListRow, UpdateList } from "@/components/film/UpdateList";
import { env } from "@/env";
import { entityUpdatesInOrder } from "@/lib/update-order";

/** The film an update is about, for its row's title (NEU-3049, NEU-3050). Both or neither: an
 *  update from an API older than NEU-3049 has no film fields at all, and a title with no ref
 *  would have nowhere to link. */
function filmOf(event: EntityEvent): UpdateFilm | undefined {
  if (!event.film_ref || !event.film_title) return undefined;
  return { ref: event.film_ref, title: event.film_title, parts: event };
}

/**
 * An entity page's **Recent activity**: the attach, detach and `canceled` cards this entity's
 * own follow would deliver (EF-18), newest first.
 *
 * The same row the film page's Latest updates draws ({@link UpdateList}), over the same event
 * fields, so the reader sees the update they would get, not a preview of one.
 *
 * **One flat list, newest first by the day each update happened** (NEU-3085 D-1, D-2), with no
 * day or group headings: each row carries its own date and source. The order is
 * `entityUpdatesInOrder`'s, over every update loaded so far, so a row from "Load more" lands in
 * date order. Each row also names its film, linked, with its title parenthetical (NEU-3049,
 * NEU-3050): a sentence is written to sit under its film ("… is now listed in the crew."), and this
 * is the one list whose rows are on different films.
 *
 * **First on the page, and folded** (NEU-3070): the five newest rows, then "Show all N", which
 * opens the rest in place. Every loaded row is in the HTML, the folded ones `hidden`. An entity
 * with no updates gets no section (D-9). A link to one row (`#event-<id>`) opens the fold and
 * lands on it, as on a film page (D-8).
 *
 * Paging is keyset, so it appends rather than replacing: the first page is server-rendered by
 * the route's loader and "Load more" fetches the next cursor browser-side (unsigned — the
 * request already carries the visitor's own IP, `lib/ssr-origin.ts`). A page holds 100, the
 * API's maximum, so "Show all" nearly always opens everything (D-6). Past that the total is
 * unknown: the heading gives no count, the button reads "Show all", and "Load more" shows under
 * the cards while the list is open. A page that comes back null means the entity 404'd between
 * the two requests, which ends the list rather than throwing over a card stream.
 */
export function EntityActivitySection({
  kind,
  entityRef,
  initial,
}: {
  kind: EntityEventsKind;
  entityRef: string;
  initial: EntityEventsPage;
}) {
  const [items, setItems] = useState(initial.items);
  const [cursor, setCursor] = useState(initial.next_cursor);
  const [loading, setLoading] = useState(false);

  // Reset when the loader hands over a different page — React's documented "adjusting state
  // when a prop changes", not an effect, so the new entity never paints behind the old one's
  // cards. The header's `SearchBox` is what makes this reachable: searching a second person
  // from a person page is a same-route navigation, so this component stays mounted across it
  // and `useState` alone would keep the first person's stream while `entityRef` moved on —
  // "Load more" would then append the second person's page 2 under the first person's page 1.
  const [synced, setSynced] = useState(initial);
  if (synced !== initial) {
    setSynced(initial);
    setItems(initial.items);
    setCursor(initial.next_cursor);
  }

  async function loadMore() {
    if (loading || !cursor) return;
    setLoading(true);
    try {
      const next = await getEntityEvents(env.apiBaseUrl, kind, entityRef, {
        limit: ENTITY_EVENTS_PAGE_SIZE,
        cursor,
      });
      setItems((prev) => [...prev, ...(next?.items ?? [])]);
      setCursor(next?.next_cursor ?? null);
    } finally {
      setLoading(false);
    }
  }

  if (items.length === 0) return null;
  const rows: UpdateListRow[] = entityUpdatesInOrder(items).map((row) => ({
    ...row,
    film: filmOf(row.event),
  }));
  // With a next page the total is unknown, so neither the heading nor the button gives one.
  const total = cursor ? undefined : items.length;

  return (
    <section className="mt-8">
      <div className="mb-4 flex items-baseline gap-2">
        <h2 className="text-sm font-semibold text-foreground">
          Recent activity
          {total !== undefined && (
            <>
              {" "}
              <span className="font-normal text-muted-foreground">({total})</span>
            </>
          )}
        </h2>
        {/* After the count, outside the heading so its name is unchanged (NEU-3086, D-2). */}
        <UpdateSourcesInfo newsLabel={LINKED_OUTLET_LABEL} />
      </div>
      <UpdateList
        rows={rows}
        total={total}
        after={(fold) =>
          // Only while every loaded row shows: appending under a folded list would add rows
          // nobody can see. A list too short to fold is always open.
          cursor &&
          (fold.open || !fold.folds) && (
            <div className="mt-6 text-center">
              <button
                type="button"
                onClick={loadMore}
                disabled={loading}
                className="min-h-11 rounded-md border border-border px-4 py-2 text-sm font-medium text-foreground transition-colors hover:bg-muted disabled:opacity-50 md:min-h-0"
              >
                {loading ? "Loading…" : "Load more"}
              </button>
            </div>
          )
        }
      />
    </section>
  );
}
