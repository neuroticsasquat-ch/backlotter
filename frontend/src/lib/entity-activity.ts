import type { EntityEvent } from "@/api/types";

/**
 * Whether a trade outlet has covered this update, which picks its row's source and its
 * "Unconfirmed" pill (NEU-3085 D-5, D-7).
 *
 * The backend's `news_backed`, from a linked story and never from `provenance` (CONTEXT.md
 * **News-backed**). An update with no flag came from an API older than NEU-3051, in the minutes
 * between the two deploys, and nothing validates these payloads at runtime: for that update
 * `provenance` is the nearest thing on it, wrong only for a beat whose coverage came or went
 * after it was carded.
 */
export function isNewsBacked(event: EntityEvent): boolean {
  return event.news_backed ?? event.provenance === "story";
}
