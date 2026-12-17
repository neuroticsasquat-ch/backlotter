import type { ArcStage, FeedVia } from "@/api/types";
import type { FollowBlock, UpdateGroup } from "@/lib/feed-groups";

/** The canonical arc, ascending — mirrors the backend's derivation order. These are the
 *  stepper's steps: `canceled` is not one, so it is absent here (UX-9). A film before its shoot,
 *  rumored or planned, is In development; "Announced" is an update, never a stage (NEU-3083). */
export const ARC_STAGES: readonly ArcStage[] = [
  "in_development",
  "shooting",
  "wrapped",
  "released",
];

/** Display label for each arc stage. */
export const ARC_STAGE_LABELS: Record<ArcStage, string> = {
  in_development: "In development",
  shooting: "Shooting",
  wrapped: "Wrapped",
  released: "Released",
  canceled: "Canceled",
};

/** Display label for a film's arc stage, for use where a null release year would leave a
 *  hole. Falls back to "In development", the first step, for a stage the frontend doesn't
 *  know, an older API's `announced` included — the backend derives the same default for an
 *  unmapped or absent TMDB status, and rendering nothing here would put an empty "()" on
 *  screen. */
export function arcStageLabel(stage: ArcStage): string {
  return ARC_STAGE_LABELS[stage] ?? ARC_STAGE_LABELS.in_development;
}

/** What to call each beat on screen. Equal, key for key, to the backend's `DIGEST_BEAT_LABELS`
 *  (NR-14), because the digest mail and the card are the same beat described twice and a
 *  reader who gets both must not have to work out that they agree. `labels.test.ts` pins this
 *  map to a copy of the digest's, so change the two together.
 *
 *  There is no `other` entry: the digest has none, and the backend hides `other` on every surface
 *  (`HIDDEN_EVENT_TYPES`). Nor is there a `credit_removed`, which the backend split into
 *  `cast_removed` / `crew_removed` (NR-9) — a stray one reads "Credit Removed" via the fallback.
 *
 *  The organisation beats read **Studio** and **Franchise**, never `company` / `collection`
 *  (EF-19): the code keeps the payload's words and the reader never sees them. */
export const EVENT_TYPE_LABELS: Record<string, string> = {
  announced: "Announced",
  // The film is not happening. One card per film (`ONCE_PER_FILM_EVENT_TYPES`), and the end of
  // the alert window for it (NEU-1417).
  canceled: "Canceled",
  casting: "Casting",
  crew_attached: "Crew attached",
  // A credit leaving the film, split by role (NR-9, NR-13).
  cast_removed: "Cast departure",
  crew_removed: "Crew departure",
  // A studio or a franchise joining or leaving the film — the attachment stream an entity
  // follow delivers (EF-3, M2). Both halves of each pair are spelled out: a detachment is as
  // much news as an attachment, and the title-case fallback would render "Company Removed",
  // which names neither the right thing nor the right word for it.
  company_attached: "Studio attached",
  company_removed: "Studio removed",
  company_replaced: "Studio replaced",
  collection_attached: "Franchise attached",
  collection_removed: "Franchise removed",
  production_start: "Production started",
  production_wrap: "Production wrapped",
  release_date: "Release date",
  // Catalog-sourced, one card per (film, monetization type) the first time a poll sees the film
  // on a provider (D-28). Spelled out here rather than left to the title-case fallback, which
  // would render "Now Available".
  now_available: "Now available",
  trailer: "New trailer",
  first_look: "First look",
};

/** The heading over each update group (NEU-3082, D-1). The order is `UPDATE_GROUPS`'s, not this
 *  map's. Equal, key for key, to the digest's `UPDATE_GROUP_LABELS` in `digest_sender.py`:
 *  `labels.test.ts` pins this map to a literal copy, as `test_digest_ranking.py` pins that one,
 *  so change the two together. */
export const UPDATE_GROUP_LABELS: Record<UpdateGroup, string> = {
  news: "In the news",
  film: "Film updates",
  cast_crew: "Cast and crew changes",
  studio_franchise: "Studio and franchise changes",
  other: "Other updates",
};

/** The **trust note**: one small line under a group's heading saying where its updates come from
 *  and how far to rely on them (D-1, D-3), and, on a film or entity page, the source at the end
 *  of each update row with no linked story (NEU-3085 D-5). None under In the news, whose lines
 *  each name their outlet. "From TMDB" says where a fact came from, not that it is right. Pinned to the digest's
 *  `TRUST_NOTES` the same way as the labels above. */
export const TRUST_NOTES: Record<UpdateGroup, string | null> = {
  news: null,
  film: "From TMDB",
  cast_crew: "Listed on TMDB, not verified",
  studio_franchise: "Listed on TMDB, not verified",
  other: "Listed on TMDB, not verified",
};

/** The heading over each follow block on a timeline day (FB-1). The order is `FOLLOW_BLOCKS`'s.
 *  "Studios" is screen vocabulary for the follow graph's `company` (EF-19). */
export const FOLLOW_BLOCK_LABELS: Record<FollowBlock, string> = {
  films: "Films",
  people: "People",
  studios: "Studios",
  franchises: "Franchises",
};

/** An entity row's headline when the catalog can no longer name the entity (`via.name` null,
 *  FB-10). Rendered unlinked — `via.ref` is null with it. */
export const ENTITY_FALLBACK_NAMES: Record<FeedVia["entity_type"], string> = {
  person: "A person you follow",
  company: "A studio you follow",
  franchise: "A franchise you follow",
};

/** The route an entity row's headline links under, `${segment}/${via.ref}`. The follow graph's
 *  `company` and `franchise` are the `/studio` and `/franchise` pages (EF-19), as the digest's
 *  `_FOLLOWING_ROUTES` maps them. */
export const ENTITY_ROUTE_SEGMENTS: Record<FeedVia["entity_type"], string> = {
  person: "/person",
  company: "/studio",
  franchise: "/franchise",
};

/** Display label for an event's beat (event_type). Unknown types fall back to title case. */
export function eventTypeLabel(eventType: string): string {
  return (
    EVENT_TYPE_LABELS[eventType] ??
    eventType
      .split(/[_\s]+/)
      .map((word) => (word ? word[0].toUpperCase() + word.slice(1) : word))
      .join(" ")
  );
}

/** An event's confidence (D-9) in the card's words. The backend's vocabulary is `confirmed` |
 *  `rumored`; the card says `unconfirmed` for the second and shows nothing for the first
 *  (NEU-3074). Badged only where a trade story is linked: In the news on the feeds, and a row
 *  with a linked story on a film or entity page (NEU-3085 D-7). Anything that is not `confirmed` reads as
 *  unconfirmed — a value the frontend doesn't know must never be promoted to confirmed. */
export function confidenceLabel(confidence: string): "confirmed" | "unconfirmed" {
  return confidence === "confirmed" ? "confirmed" : "unconfirmed";
}

/** Marker on an event a later event retracted (D-2). The original stays in place on every
 *  surface; this is the whole of the change to it. */
export const RETRACTED_LABEL = "later retracted";

/** The DOM id every event card carries, so a retraction marker can anchor to the card that
 *  superseded it — on the same film page, or from the feed via `/film/<ref>#<id>`. */
export function eventAnchorId(eventId: string): string {
  return `event-${eventId}`;
}
