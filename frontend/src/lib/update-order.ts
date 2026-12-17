import type { EntityEvent, FilmDayGroup, FilmEvent } from "@/api/types";
import { isNewsBacked } from "@/lib/entity-activity";

/** A sortable key for an ISO-8601 instant, in milliseconds, that survives the mixed fractional
 *  precision the backend emits.
 *
 *  Two trailers published in the same TMDB second are pushed 1µs apart so both can card
 *  (backend `_TIE_BREAK_STEP`), and Pydantic drops the fractional part entirely when it is
 *  zero — so the pair serialises as `…T00:00:00Z` and `…T00:00:00.000001Z`. Comparing those as
 *  strings puts the *older* one first (`"Z"` > `"."`), and `Date.parse` alone truncates to
 *  milliseconds and calls them equal. Neither orders the nudge the backend went to the trouble
 *  of making, so the sub-millisecond digits are added back on by hand. */
export function instantKey(iso: string): number {
  const fraction = /\.(\d+)/.exec(iso)?.[1] ?? "";
  // Date.parse already consumes the first three fractional digits as milliseconds; anything
  // past them is the sub-millisecond remainder, as a fraction of one.
  const subMs = fraction.length > 3 ? Number(`0.${fraction.slice(3)}`) : 0;
  return Date.parse(iso) + subMs;
}

/** One row of a page's update list (NEU-3085): the event, whether a trade story is linked to it,
 *  which picks the row's source (D-5) and its "Unconfirmed" pill (D-7). */
export interface UpdateRowData<E extends FilmEvent = FilmEvent> {
  event: E;
  newsBacked: boolean;
}

/** Newest `occurred_at` first. `Array.prototype.sort` is stable, so equal times keep the order
 *  the rows came in. */
const byOccurredDesc = (a: UpdateRowData, b: UpdateRowData) =>
  instantKey(b.event.occurred_at) - instantKey(a.event.occurred_at);

/**
 * A film page's updates as one list, newest first by the day each happened (NEU-3085 D-1, D-2).
 *
 * Joins every day's `news_events` (each with a linked story) and `tmdb_events` (none), then sorts
 * on `occurred_at`. Two with the same time go later-published first, on `created_at`, and two
 * with the same of both keep the order the page read them in before: newest day first, a day's
 * news before its TMDB updates, each list newest first (the API sends each oldest first).
 *
 * No clock is read, so the server render and the first client paint agree (UX-5).
 */
export function filmUpdatesInOrder(dayGroups: FilmDayGroup[]): UpdateRowData[] {
  const rows = dayGroups.flatMap((day) => [
    ...[...day.news_events].reverse().map((event) => ({ event, newsBacked: true })),
    ...[...day.tmdb_events].reverse().map((event) => ({ event, newsBacked: false })),
  ]);
  return rows.sort(
    (a, b) =>
      byOccurredDesc(a, b) || instantKey(b.event.created_at) - instantKey(a.event.created_at),
  );
}

/**
 * An entity page's loaded updates as one list, newest first by the day each happened (NEU-3085
 * D-2). The API sends them latest-published first, and the sort is stable, so that settles ties.
 *
 * Takes every update loaded so far, not one page of them, so a row from "Load more" lands in date
 * order among the rows already there.
 */
export function entityUpdatesInOrder(items: EntityEvent[]): UpdateRowData<EntityEvent>[] {
  return items.map((event) => ({ event, newsBacked: isNewsBacked(event) })).sort(byOccurredDesc);
}
