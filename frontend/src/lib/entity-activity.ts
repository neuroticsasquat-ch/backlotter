import type { EntityEvent } from "@/api/types";
import { ENTITY_UPDATE_TYPE_MAP, type EntityUpdateType } from "@/lib/feed-groups";
import { dayKey, formatDayHeading } from "@/lib/format";

/** One update type's cards under a day's Not yet reported, newest first. */
export interface ActivityUpdateTypeGroup {
  key: EntityUpdateType;
  label: string;
  events: EntityEvent[];
}

/** One day of an entity page's Recent activity (NEU-3051). */
export interface ActivityDay {
  /** UTC "YYYY-MM-DD" of the cards' `created_at`: the React key, and the day each card takes
   *  for its "first seen" disclosure. */
  dayKey: string;
  /** Human heading, e.g. "Sunday, September 20, 2026". */
  heading: string;
  /** In the news: the cards an outlet has covered, newest first. Empty when there are none. */
  news: EntityEvent[];
  /** Not yet reported, by update type in `ENTITY_UPDATE_TYPE_MAP`'s order. Holds only the
   *  update types with a card that day, so it is empty when the section is. */
  notYetReported: ActivityUpdateTypeGroup[];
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
 * Lay an entity's cards out the way the timeline lays out its entity blocks: by day, then In
 * the news before Not yet reported, then, under Not yet reported, by update type.
 *
 * Takes every card the page has loaded, not one page of them. The list is keyset-paged, so a
 * day usually straddles the boundary between two pages, and laying out the whole list is what
 * makes it one day after Load more rather than two. That is also why this is done here and not
 * by the API, as the film page's `FilmDayGroup` is.
 *
 * The day is the UTC day of `created_at`, the axis the list is ordered and paged on (ADR-0016).
 * Days, and the cards within whatever they are filed under, keep the order they came in, which
 * from the API is newest first. No clock is read, so the server render and the first client
 * paint agree.
 */
export function layoutEntityActivity(events: EntityEvent[]): ActivityDay[] {
  const map = ENTITY_UPDATE_TYPE_MAP;
  const days = new Map<
    string,
    { heading: string; news: EntityEvent[]; byType: Map<EntityUpdateType, EntityEvent[]> }
  >();
  for (const event of events) {
    const key = dayKey(event.created_at);
    let day = days.get(key);
    if (!day) {
      days.set(key, (day = { heading: formatDayHeading(key), news: [], byType: new Map() }));
    }
    if (isNewsBacked(event)) {
      day.news.push(event);
      continue;
    }
    const type = map.byEventType.get(event.event_type) ?? map.fallback;
    const filed = day.byType.get(type);
    if (filed) filed.push(event);
    else day.byType.set(type, [event]);
  }
  return [...days].map(([key, day]) => ({
    dayKey: key,
    heading: day.heading,
    news: day.news,
    notYetReported: map.order.flatMap((type) => {
      const filed = day.byType.get(type);
      return filed ? [{ key: type, label: map.labels[type], events: filed }] : [];
    }),
  }));
}
