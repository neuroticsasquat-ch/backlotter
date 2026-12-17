import type { EntityEvent } from "@/api/types";
import { type CardUpdateGroup, groupCardsByUpdateGroup } from "@/lib/feed-groups";
import { dayKey, formatDayHeading } from "@/lib/format";

/** One day of an entity page's Recent activity (NEU-3051). */
export interface ActivityDay {
  /** UTC "YYYY-MM-DD" of the cards' `created_at`: the React key, and the day each card takes
   *  for its "first seen" disclosure. */
  dayKey: string;
  /** Human heading, e.g. "Sunday, September 20, 2026". */
  heading: string;
  /** The day's update groups in `UPDATE_GROUPS` order (NEU-3082, D-5), In the news first. Holds
   *  only the groups with a card that day; each keeps its cards newest first. */
  groups: CardUpdateGroup<EntityEvent>[];
}

/**
 * Whether a trade outlet has covered this card, which is what files it under In the news.
 *
 * The backend's `news_backed`, from a linked story and never from `provenance` (CONTEXT.md
 * **News-backed**). A card with no flag came from an API older than NEU-3051, in the minutes
 * between the two deploys, and nothing validates these payloads at runtime: for that card
 * `provenance` is the nearest thing on it, wrong only for a beat whose coverage came or went
 * after it was carded.
 */
export function isNewsBacked(event: EntityEvent): boolean {
  return event.news_backed ?? event.provenance === "story";
}

/**
 * Lay an entity's cards out the way the timeline lays out its entity blocks: by day, then by
 * update group — In the news, then each other card in the group its type picks.
 *
 * Takes every card the page has loaded, not one page of them. The list is keyset-paged, so a
 * day usually straddles the boundary between two pages, and laying out the whole list is what
 * makes it one day after Load more rather than two. That is also why this is done here and not
 * by the API, as the film page's `FilmDayGroup` is.
 *
 * The day is the UTC day of `created_at`, the axis the list is ordered and paged on (ADR-0016).
 * Days, and the cards within whatever group they are in, keep the order they came in, which
 * from the API is newest first. No clock is read, so the server render and the first client
 * paint agree.
 */
export function layoutEntityActivity(events: EntityEvent[]): ActivityDay[] {
  const days = new Map<
    string,
    { heading: string; news: EntityEvent[]; unreported: EntityEvent[] }
  >();
  for (const event of events) {
    const key = dayKey(event.created_at);
    let day = days.get(key);
    if (!day) days.set(key, (day = { heading: formatDayHeading(key), news: [], unreported: [] }));
    (isNewsBacked(event) ? day.news : day.unreported).push(event);
  }
  return [...days].map(([key, day]) => ({
    dayKey: key,
    heading: day.heading,
    groups: groupCardsByUpdateGroup(day.news, day.unreported),
  }));
}
