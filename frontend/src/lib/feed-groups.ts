import type { FeedDayItem, FeedVia, FilmEvent } from "@/api/types";
import {
  ENTITY_UPDATE_TYPE_LABELS,
  FOLLOW_BLOCK_LABELS,
  UPDATE_TYPE_LABELS,
} from "@/components/film/labels";
import { dayKey, formatDayHeading } from "@/lib/format";

export interface FeedDayGroup {
  /** UTC "YYYY-MM-DD" — a stable React key for the day section. */
  dayKey: string;
  /** Human heading, e.g. "Monday, June 23, 2026". */
  heading: string;
  items: FeedDayItem[];
}

/**
 * Bucket a backend-ordered grouped feed (`day DESC`, then **film order**: most popular first,
 * title breaking ties, NEU-3069) into per-day sections. Each item is already one (film, day) row
 * carrying a "YYYY-MM-DD" `day`, so we bucket on that string directly. Preserving the backend
 * order means groups come out
 * newest-day-first with a deterministic within-day order — no sorting, no `Date.now()`, so SSR and
 * client output match.
 */
export function groupByDay(items: FeedDayItem[]): FeedDayGroup[] {
  const groups: FeedDayGroup[] = [];
  for (const item of items) {
    const last = groups[groups.length - 1];
    if (last && last.dayKey === item.day) {
      last.items.push(item);
    } else {
      groups.push({ dayKey: item.day, heading: formatDayHeading(item.day), items: [item] });
    }
  }
  return groups;
}

export interface FeedDaySplit {
  /** Items a news outlet reported — these lead the day. */
  newsBacked: FeedDayItem[];
  /** Items only TMDB has. */
  tmdbOnly: FeedDayItem[];
}

/**
 * Natural English sort key for a film title: strips leading "A ", "An ", "The "
 * (case-insensitive) before comparing.
 */
function naturalSortKey(title: string): string {
  return title.replace(/^(a|an|the)\s+/i, "").toLowerCase();
}

/** Natural title order, then the raw title, so two titles equal under the natural key still
 *  compare deterministically. Orders an entity row's lines only: film rows keep the backend's
 *  film order (NEU-3069). */
function compareFilmTitles(a: FeedDayItem, b: FeedDayItem): number {
  const cmp = naturalSortKey(a.film_title).localeCompare(naturalSortKey(b.film_title));
  return cmp !== 0 ? cmp : a.film_title.localeCompare(b.film_title);
}

/**
 * Partition one day's items into the news-backed and TMDB-only sections the feed renders, in that
 * order. Keys off the backend's `news_backed` flag (`EXISTS(event_story)`), never `provenance`: an
 * event born on TMDB that a trade later covers is news-backed from then on, and must move section
 * without moving day.
 *
 * Partitions only: each bucket keeps the order the backend sent, which is film order (NEU-3069).
 * Sorting nothing here is what makes the server render and the first client render agree.
 */
export function splitByNewsBacked(items: FeedDayItem[]): FeedDaySplit {
  const newsBacked: FeedDayItem[] = [];
  const tmdbOnly: FeedDayItem[] = [];
  for (const item of items) {
    (item.news_backed ? newsBacked : tmdbOnly).push(item);
  }
  return { newsBacked, tmdbOnly };
}

/**
 * The update types a grouped section is laid out by, most significant first (NR-3). A
 * hand-written list rather than a derivation from the backend's arc ranking (`_EVENT_STAGE`):
 * Crew, Studios and Franchise tie there, and their order is a product choice (people before
 * organisations); `canceled` ranks highest there, yet a reader looks for a cancellation where a
 * film's status lives. Other updates trails, and takes any type the map below does not know.
 */
export const UPDATE_TYPES = [
  "now_available",
  "trailer",
  "release_date",
  "production_status",
  "cast",
  "crew",
  "studios",
  "franchise",
  "other",
] as const;

export type UpdateType = (typeof UPDATE_TYPES)[number];

/** Which update type each known `event_type` files under. A `Map`, so an `event_type` that
 *  happens to name an `Object.prototype` member falls through to Other updates like any other. */
const UPDATE_TYPE_OF_EVENT = new Map<string, UpdateType>([
  ["now_available", "now_available"],
  ["trailer", "trailer"],
  ["release_date", "release_date"],
  ["production_start", "production_status"],
  ["production_wrap", "production_status"],
  ["canceled", "production_status"],
  ["casting", "cast"],
  ["cast_removed", "cast"],
  ["crew_attached", "crew"],
  ["crew_removed", "crew"],
  ["company_attached", "studios"],
  ["company_removed", "studios"],
  ["collection_attached", "franchise"],
  ["collection_removed", "franchise"],
]);

/**
 * The update types an entity block's Not yet reported is laid out by (FB-4): the attachment
 * stream an entity follow delivers, joins before leaves. `canceled` is neither — ADR-0019
 * rejected modelling a cancellation as a detachment — so it is its own heading, last before
 * Other updates. A second literal beside `UPDATE_TYPES`, never merged with it: `casting` is Cast
 * under Films and Attached under People.
 */
export const ENTITY_UPDATE_TYPES = ["attached", "detached", "canceled", "other"] as const;

export type EntityUpdateType = (typeof ENTITY_UPDATE_TYPES)[number];

const ENTITY_UPDATE_TYPE_OF_EVENT = new Map<string, EntityUpdateType>([
  ["casting", "attached"],
  ["crew_attached", "attached"],
  ["company_attached", "attached"],
  ["collection_attached", "attached"],
  ["cast_removed", "detached"],
  ["crew_removed", "detached"],
  ["company_removed", "detached"],
  ["collection_removed", "detached"],
  ["canceled", "canceled"],
]);

/** One way of laying a section out by update type: its headings in render order, which heading
 *  each known `event_type` files under, the heading for any type it does not know, and what each
 *  heading reads. */
export interface UpdateTypeMap<K extends string> {
  order: readonly K[];
  byEventType: ReadonlyMap<string, K>;
  fallback: K;
  labels: Record<K, string>;
}

/** The Films block's layout, and the global feed's (NR-3). */
export const FILM_UPDATE_TYPE_MAP: UpdateTypeMap<UpdateType> = {
  order: UPDATE_TYPES,
  byEventType: UPDATE_TYPE_OF_EVENT,
  fallback: "other",
  labels: UPDATE_TYPE_LABELS,
};

/** The People, Studios and Franchises blocks' layout (FB-4). */
export const ENTITY_UPDATE_TYPE_MAP: UpdateTypeMap<EntityUpdateType> = {
  order: ENTITY_UPDATE_TYPES,
  byEventType: ENTITY_UPDATE_TYPE_OF_EVENT,
  fallback: "other",
  labels: ENTITY_UPDATE_TYPE_LABELS,
};

export interface UpdateTypeRow {
  /** The whole feed row, so the film's full header renders under every heading it appears in. */
  item: FeedDayItem;
  /** Only this heading's events, in the backend's order. Empty for a no-events fallback row. */
  events: FilmEvent[];
}

export interface UpdateTypeGroup<K extends string = UpdateType> {
  key: K;
  label: string;
  rows: UpdateTypeRow[];
}

/**
 * Lay a day's feed rows out by update type: headings in the map's order, each holding one row
 * per film that changed that way, each row holding only that heading's events (NR-3, NR-4).
 * A film with changes of two types sits under both. Headings with nothing under them are left
 * out, and films keep the order they came in, so the backend's film order survives under every
 * heading (NEU-3069).
 *
 * Section-agnostic on purpose (NR-7): it never reads `news_backed` and leaves events, sources
 * included, untouched — `FeedDayGroups` alone decides which section is grouped. Block-agnostic
 * too (FB-4): the caller picks the map, and without one gets the Films block's, which is what
 * the global feed has always laid out. A row that arrives with no events (the NEU-1212
 * fallback) is filed under each of its `event_types`.
 */
export function groupByUpdateType(items: FeedDayItem[]): UpdateTypeGroup[];
export function groupByUpdateType<K extends string>(
  items: FeedDayItem[],
  map: UpdateTypeMap<K>,
): UpdateTypeGroup<K>[];
export function groupByUpdateType(
  items: FeedDayItem[],
  map: UpdateTypeMap<string> = FILM_UPDATE_TYPE_MAP,
): UpdateTypeGroup<string>[] {
  const typeOf = (eventType: string) => map.byEventType.get(eventType) ?? map.fallback;
  // Keyed by the row object, not `film_ref`: a caller passing both of a day's sections would
  // hand in the same film twice, and those are two rows, not one.
  const byType = new Map<string, Map<FeedDayItem, UpdateTypeRow>>();
  const rowFor = (type: string, item: FeedDayItem): UpdateTypeRow => {
    let rows = byType.get(type);
    if (!rows) byType.set(type, (rows = new Map()));
    let row = rows.get(item);
    if (!row) rows.set(item, (row = { item, events: [] }));
    return row;
  };
  for (const item of items) {
    if (item.events.length > 0) {
      for (const event of item.events) rowFor(typeOf(event.event_type), item).events.push(event);
    } else {
      for (const eventType of item.event_types) rowFor(typeOf(eventType), item);
    }
  }
  return map.order.flatMap((key) => {
    const rows = byType.get(key);
    return rows ? [{ key, label: map.labels[key], rows: [...rows.values()] }] : [];
  });
}

/** The follow blocks a timeline day is laid out in, in their fixed order (FB-1). */
export const FOLLOW_BLOCKS = ["films", "people", "studios", "franchises"] as const;

export type FollowBlock = (typeof FOLLOW_BLOCKS)[number];

const FOLLOW_BLOCK_OF_ENTITY_TYPE: Record<FeedVia["entity_type"], FollowBlock> = {
  person: "people",
  company: "studios",
  franchise: "franchises",
};

export interface FollowBlockGroup {
  key: FollowBlock;
  label: string;
  items: FeedDayItem[];
}

/**
 * Partition one day's timeline rows into follow blocks, in `FOLLOW_BLOCKS` order, keyed on the
 * row's reach (`via?.entity_type`). A row with `via` null — or with no `via` at all, from a
 * backend older than the field (FB-9) — is a title row and lands in Films, so against that
 * backend every row does and the day reads as it always has. Blocks with no rows are left out
 * (FB-1), and rows keep the order they came in.
 */
export function groupByFollowBlock(items: FeedDayItem[]): FollowBlockGroup[] {
  const byBlock = new Map<FollowBlock, FeedDayItem[]>();
  for (const item of items) {
    const key = item.via ? FOLLOW_BLOCK_OF_ENTITY_TYPE[item.via.entity_type] : "films";
    // A reach this frontend has no block for (a newer backend's) is dropped, never filed as a
    // film row: it did not reach the reader through a title follow.
    if (!key) continue;
    let blockItems = byBlock.get(key);
    if (!blockItems) byBlock.set(key, (blockItems = []));
    blockItems.push(item);
  }
  return FOLLOW_BLOCKS.flatMap((key) => {
    const blockItems = byBlock.get(key);
    return blockItems ? [{ key, label: FOLLOW_BLOCK_LABELS[key], items: blockItems }] : [];
  });
}

/** A row's reach as text: `title` for a title row, `${entity_type}:${entity_id}` otherwise. */
function reachKey(via: FeedVia | null | undefined): string {
  return via ? `${via.entity_type}:${via.entity_id}` : "title";
}

/**
 * A timeline row's React key, `${reach}:${film_ref}` (FB-9). The film alone no longer
 * identifies a row: a film-day reached by a title follow and by two entity follows is three rows
 * (FB-5).
 */
export function rowKey(item: FeedDayItem): string {
  return `${reachKey(item.via)}:${item.film_ref}`;
}

export interface EntityLine {
  /** The row the card came in on, for the film it is about: the line's headline link. */
  item: FeedDayItem;
  event: FilmEvent;
}

export interface EntityRow {
  /** `${entity_type}:${entity_id}` — the entity's reach, a stable React key. */
  key: string;
  via: FeedVia;
  lines: EntityLine[];
}

/** People sort by name as written, casefolded — "The" is not how a person's name starts.
 *  Studios and franchises sort as titles do (FB-6). */
function entitySortKey(via: FeedVia): string {
  const name = via.name ?? "";
  return via.entity_type === "person" ? name.toLowerCase() : naturalSortKey(name);
}

function compareEntities(a: FeedVia, b: FeedVia): number {
  // An entity the catalog cannot name (FB-10) has nothing to sort by, so it trails.
  if ((a.name === null) !== (b.name === null)) return a.name === null ? 1 : -1;
  const cmp = entitySortKey(a).localeCompare(entitySortKey(b));
  return cmp !== 0 ? cmp : a.entity_id.localeCompare(b.entity_id);
}

/**
 * Merge a section's entity-reach rows into one row per `(entity_type, entity_id)` (FB-3): the
 * backend ships one row per (entity, film), and the reader sees the entity once with a line per
 * card, each tagged with its film. Rows sort by entity name (`compareEntities`), ties on
 * `entity_id`; lines by the film's natural title, then the backend's event order (FB-6).
 *
 * Takes one day's section as feed rows, or one update type's rows of it as `groupByUpdateType`
 * hands them back — those carry only their heading's events, so an entity row under Attached
 * holds only its attachments (NR-4, per entity). Never reads `day` or `news_backed`. Title rows
 * (no `via`) are not entity rows and are skipped, and so is an entity left with no lines: the
 * backend that ships `via` always ships events, so only a no-events fallback row has none.
 */
export function groupByEntity(rows: (FeedDayItem | UpdateTypeRow)[]): EntityRow[] {
  const byEntity = new Map<string, { via: FeedVia; rows: UpdateTypeRow[] }>();
  for (const input of rows) {
    const row = "item" in input ? input : { item: input, events: input.events };
    const reach = row.item.via;
    if (!reach) continue;
    const key = reachKey(reach);
    let entity = byEntity.get(key);
    if (!entity) byEntity.set(key, (entity = { via: reach, rows: [] }));
    entity.rows.push(row);
  }
  return [...byEntity]
    .map(([key, entity]) => ({
      key,
      via: entity.via,
      // A stable sort, so a film's events keep the backend's order among themselves.
      lines: [...entity.rows]
        .sort((a, b) => compareFilmTitles(a.item, b.item))
        .flatMap(({ item, events }) => events.map((event) => ({ item, event }))),
    }))
    .filter((entity) => entity.lines.length > 0)
    .sort((a, b) => compareEntities(a.via, b.via));
}

export interface EventDayGroup {
  /** UTC "YYYY-MM-DD" — a stable React key for the day section. */
  dayKey: string;
  /** Human heading, e.g. "Monday, June 23, 2026". */
  heading: string;
  /** The day's events, newest-first. */
  events: FilmEvent[];
}

/**
 * Bucket a film's events into per-day sections, newest day first and newest event first within a
 * day. Input must be ascending by `created_at` (the order `GET /films/{slug}` returns); we reverse
 * a copy — deterministic, no `Date.now()`, so SSR and client output match — then bucket adjacent
 * events sharing a UTC day key derived from `created_at`.
 */
export function groupEventsByDay(events: FilmEvent[]): EventDayGroup[] {
  const groups: EventDayGroup[] = [];
  for (const event of [...events].reverse()) {
    const key = dayKey(event.created_at);
    const last = groups[groups.length - 1];
    if (last && last.dayKey === key) {
      last.events.push(event);
    } else {
      groups.push({ dayKey: key, heading: formatDayHeading(key), events: [event] });
    }
  }
  return groups;
}

/** How many posters the day's strip renders at most. The row clips to whatever fits its width,
 *  so the true count on screen is smaller — this is only a ceiling that stops a backfill day
 *  (ADR-0016 notes those run to 70+ rows) from loading dozens of images to clip all but a few. */
export const MAX_DAY_POSTERS = 8;

/** A day section's rows, as its renderer draws them. The section is In the news or Not yet
 *  reported; the kind is what a row is — a film (`FeedDayCard`, or a film row under an update
 *  type) in the Films block, an entity (`EntityRow`) in People, Studios and Franchises. */
export type FilmSectionLayout =
  | { section: "news"; kind: "films"; rows: FeedDayItem[] }
  | { section: "not_yet_reported"; kind: "films"; groups: UpdateTypeGroup[] };

export interface EntityUpdateTypeGroup {
  key: EntityUpdateType;
  label: string;
  /** This heading's rows merged per entity, as `groupByEntity` hands them back. */
  rows: EntityRow[];
}

export type EntitySectionLayout =
  | { section: "news"; kind: "entities"; rows: EntityRow[] }
  | { section: "not_yet_reported"; kind: "entities"; groups: EntityUpdateTypeGroup[] };

export type SectionLayout = FilmSectionLayout | EntitySectionLayout;

export interface BlockLayout<S extends SectionLayout = SectionLayout> {
  key: FollowBlock;
  label: string;
  /** Only sections with rows (NEU-1467), In the news before Not yet reported. */
  sections: S[];
}

/**
 * One day laid out as it renders, top to bottom: follow blocks, their sections, and each
 * section's rows already grouped and sorted. The renderer draws exactly this and the poster strip
 * walks exactly this (D-1533.2), so the strip cannot drift from the rows under it. Holds only what
 * renders — no empty block, section or heading.
 */
export interface DayLayout<S extends SectionLayout = SectionLayout> {
  blocks: BlockLayout<S>[];
}

function filmSections(items: FeedDayItem[]): FilmSectionLayout[] {
  const { newsBacked, tmdbOnly } = splitByNewsBacked(items);
  const groups = groupByUpdateType(tmdbOnly);
  return [
    ...(newsBacked.length > 0
      ? [{ section: "news", kind: "films", rows: newsBacked } as const]
      : []),
    ...(groups.length > 0 ? [{ section: "not_yet_reported", kind: "films", groups } as const] : []),
  ];
}

function entitySections(items: FeedDayItem[]): EntitySectionLayout[] {
  const { newsBacked, tmdbOnly } = splitByNewsBacked(items);
  const rows = groupByEntity(newsBacked);
  const groups = groupByUpdateType(tmdbOnly, ENTITY_UPDATE_TYPE_MAP)
    .map(({ key, label, rows }) => ({ key, label, rows: groupByEntity(rows) }))
    .filter((group) => group.rows.length > 0);
  return [
    ...(rows.length > 0 ? [{ section: "news", kind: "entities", rows } as const] : []),
    ...(groups.length > 0
      ? [{ section: "not_yet_reported", kind: "entities", groups } as const]
      : []),
  ];
}

/**
 * The global feed's day: one Films block over every row. Never routed through
 * `groupByFollowBlock` — the feed has no follows, so a `via` there (a backend that one day sent
 * one) must not sprout entity blocks on it; every row is a film row whatever it carries.
 */
export function layoutFeedDay(items: FeedDayItem[]): DayLayout<FilmSectionLayout> {
  const sections = filmSections(items);
  return {
    blocks:
      sections.length > 0 ? [{ key: "films", label: FOLLOW_BLOCK_LABELS.films, sections }] : [],
  };
}

/**
 * The timeline's day: its rows by follow block (FB-1), each block split into In the news and Not
 * yet reported. Films lays both out as the feed does; People, Studios and Franchises merge rows
 * per entity (FB-3), Not yet reported under the entity map's headings (FB-4).
 */
export function layoutTimelineDay(items: FeedDayItem[]): DayLayout {
  return {
    blocks: groupByFollowBlock(items).flatMap(({ key, label, items: blockItems }) => {
      const sections = key === "films" ? filmSections(blockItems) : entitySections(blockItems);
      return sections.length > 0 ? [{ key, label, sections }] : [];
    }),
  };
}

function sectionFilms(section: SectionLayout): FeedDayItem[] {
  if (section.kind === "films") {
    return section.section === "news"
      ? section.rows
      : section.groups.flatMap((group) => group.rows.map((row) => row.item));
  }
  const entityRows =
    section.section === "news" ? section.rows : section.groups.flatMap((group) => group.rows);
  return entityRows.flatMap((row) => row.lines.map((line) => line.item));
}

/**
 * Every film row and entity line of a day, in the order the reader meets them: block by block,
 * In the news before Not yet reported, heading by heading, row by row, line by line. A film met
 * twice is listed twice, so this matches the rendered film links one to one.
 */
export function filmsInReadingOrder(day: DayLayout): FeedDayItem[] {
  return day.blocks.flatMap((block) => block.sections.flatMap(sectionFilms));
}

/**
 * The films the day's poster strip shows: each film with a poster once, at its first appearance
 * in reading order (D-1533.1), at most `limit` of them. The strip has no order of its own —
 * whatever rearranges the sections rearranges it. On the feed, news-backed films lead only
 * because In the news comes first; on the timeline a Films-block film leads a People-block one.
 *
 * De-duplicated by `film_ref`: one film arrives as several rows (two update types, two reaches).
 * Films without a poster are skipped rather than held as blanks. Pure, so SSR and client agree.
 */
export function dayPosterLeads(day: DayLayout, limit = MAX_DAY_POSTERS): FeedDayItem[] {
  const seen = new Set<string>();
  const leads: FeedDayItem[] = [];
  for (const item of filmsInReadingOrder(day)) {
    if (leads.length === limit) break;
    if (!item.poster_path || seen.has(item.film_ref)) continue;
    seen.add(item.film_ref);
    leads.push(item);
  }
  return leads;
}
