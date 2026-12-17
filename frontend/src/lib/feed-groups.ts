import type { FeedDayItem, FeedVia, FilmEvent } from "@/api/types";
import { FOLLOW_BLOCK_LABELS, TRUST_NOTES, UPDATE_GROUP_LABELS } from "@/components/film/labels";
import { foldShown } from "@/lib/fold";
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
 * The update groups every surface lays a day out in, in render order (NEU-3082, D-1). In the
 * news holds whatever a trade has covered, whatever its type; every other update is in the group
 * its type picks, never the one its confidence would suggest. Other updates trails, and takes
 * any type the map below does not know.
 *
 * The digest holds the same list, map, labels and notes (`digest_sender.py`'s `UPDATE_GROUPS`).
 * `feed-groups.test.ts` and `labels.test.ts` pin this side to a literal copy of D-1's table, as
 * `test_digest_ranking.py` pins that one, so change the two together.
 */
export const UPDATE_GROUPS = ["news", "film", "cast_crew", "studio_franchise", "other"] as const;

export type UpdateGroup = (typeof UPDATE_GROUPS)[number];

/** The group each known `event_type` is in when no story covers it. A `Map`, so an
 *  `event_type` that happens to name an `Object.prototype` member falls through to Other updates
 *  like any other. */
const UPDATE_GROUP_OF_EVENT = new Map<string, UpdateGroup>([
  ["now_available", "film"],
  ["trailer", "film"],
  ["release_date", "film"],
  ["production_start", "film"],
  ["production_wrap", "film"],
  ["canceled", "film"],
  ["casting", "cast_crew"],
  ["cast_removed", "cast_crew"],
  ["crew_attached", "cast_crew"],
  ["crew_removed", "cast_crew"],
  ["company_attached", "studio_franchise"],
  ["company_removed", "studio_franchise"],
  ["collection_attached", "studio_franchise"],
  ["collection_removed", "studio_franchise"],
]);

/** The group an update with no story is in: the one its type picks, else Other updates. */
export function updateGroupOf(eventType: string): UpdateGroup {
  return UPDATE_GROUP_OF_EVENT.get(eventType) ?? "other";
}

/** Whether a group's lines carry their beat pill (D-6): In the news, whose heading names no
 *  kind, and Other updates, whose heading names nothing. Elsewhere the heading names it. */
export function showsBeat(group: UpdateGroup): boolean {
  return group === "news" || group === "other";
}

/** Whether a group's lines carry the `unconfirmed` badge (D-6, NEU-3074): In the news only. The
 *  other groups' trust note speaks for every line under it. */
export function showsConfidence(group: UpdateGroup): boolean {
  return group === "news";
}

/** A group as its heading reads: its label, and its trust note, null under In the news. */
export interface UpdateGroupHeading {
  key: UpdateGroup;
  label: string;
  note: string | null;
}

function groupHeading(key: UpdateGroup): UpdateGroupHeading {
  return { key, label: UPDATE_GROUP_LABELS[key], note: TRUST_NOTES[key] };
}

export interface UpdateGroupRow {
  /** The whole feed row, so the film's full header renders in every group it appears in. */
  item: FeedDayItem;
  /** Only this group's events, in the backend's order. Empty for a no-events fallback row. */
  events: FilmEvent[];
}

export interface FeedUpdateGroup extends UpdateGroupHeading {
  rows: UpdateGroupRow[];
}

/**
 * Lay a day's feed rows out by update group, in `UPDATE_GROUPS` order: one row per film per
 * group, holding all of that film's lines for the group (D-1, D-2). A news-backed row goes whole
 * to In the news, keyed off the backend's `news_backed` (`EXISTS(event_story)`), never
 * `provenance`: an update a trade later covers moves group without moving day. Any other row's
 * events are each filed by type, so a film with a date change and a casting sits in two groups.
 *
 * Groups with nothing in them are left out, and films keep the order they came in, so the
 * backend's film order survives in every group (NEU-3069) and the server render and first client
 * render agree. Events are left untouched, sources included. A row that arrives with no events
 * (the NEU-1212 fallback) is filed under each group its `event_types` fall in.
 */
export function groupByUpdateGroup(items: FeedDayItem[]): FeedUpdateGroup[] {
  // Keyed by the row object, not `film_ref`: two reaches of one film are two rows, not one.
  const byGroup = new Map<UpdateGroup, Map<FeedDayItem, UpdateGroupRow>>();
  const rowFor = (group: UpdateGroup, item: FeedDayItem): UpdateGroupRow => {
    let rows = byGroup.get(group);
    if (!rows) byGroup.set(group, (rows = new Map()));
    let row = rows.get(item);
    if (!row) rows.set(item, (row = { item, events: [] }));
    return row;
  };
  for (const item of items) {
    if (item.news_backed) {
      rowFor("news", item).events.push(...item.events);
    } else if (item.events.length > 0) {
      for (const event of item.events)
        rowFor(updateGroupOf(event.event_type), item).events.push(event);
    } else {
      for (const eventType of item.event_types) rowFor(updateGroupOf(eventType), item);
    }
  }
  return UPDATE_GROUPS.flatMap((key) => {
    const rows = byGroup.get(key);
    return rows ? [{ ...groupHeading(key), rows: [...rows.values()] }] : [];
  });
}

export interface CardUpdateGroup<E> extends UpdateGroupHeading {
  /** This group's cards, in the order they came in. */
  events: E[];
}

/**
 * The same grouping over loose cards, for the film page's day and an entity page's day, where
 * there are no film rows to hold them (D-5): `news` are In the news, and each of `unreported` is
 * in the group its type picks. Cards keep the order they came in; empty groups are left out.
 */
export function groupCardsByUpdateGroup<E extends { event_type: string }>(
  news: E[],
  unreported: E[],
): CardUpdateGroup<E>[] {
  const byGroup = new Map<UpdateGroup, E[]>();
  if (news.length > 0) byGroup.set("news", [...news]);
  for (const event of unreported) {
    const key = updateGroupOf(event.event_type);
    const filed = byGroup.get(key);
    if (filed) filed.push(event);
    else byGroup.set(key, [event]);
  }
  return UPDATE_GROUPS.flatMap((key) => {
    const events = byGroup.get(key);
    return events ? [{ ...groupHeading(key), events }] : [];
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
 * Takes feed rows, or one update group's rows as `groupByUpdateGroup` hands them back — those
 * carry only their group's events, so an entity row under Cast and crew changes holds only its
 * roles (D-4). Never reads `day` or `news_backed`. Title rows
 * (no `via`) are not entity rows and are skipped, and so is an entity left with no lines: the
 * backend that ships `via` always ships events, so only a no-events fallback row has none.
 */
export function groupByEntity(rows: (FeedDayItem | UpdateGroupRow)[]): EntityRow[] {
  const byEntity = new Map<string, { via: FeedVia; rows: UpdateGroupRow[] }>();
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

/** One update group of a block, as its renderer draws it. The kind is what a row is: a film
 *  (`FeedDayCard` under In the news, a film row elsewhere) in the Films block, an entity
 *  (`EntityRow`) in People, Studios and Franchises. */
export type FilmGroupLayout = FeedUpdateGroup & {
  kind: "films";
  /** How many of `rows` show while the group is folded (NEU-3084 D-1): its **fold** on All
   *  updates, every row anywhere else. The renderer passes it to `useFold` as the limit, which
   *  gives it back unchanged, so the poster strip and the rows read the one number. */
  shown: number;
};

export type EntityGroupLayout = UpdateGroupHeading & {
  kind: "entities";
  /** This group's rows merged per entity, as `groupByEntity` hands them back. */
  rows: EntityRow[];
};

export type GroupLayout = FilmGroupLayout | EntityGroupLayout;

export interface BlockLayout<G extends GroupLayout = GroupLayout> {
  key: FollowBlock;
  label: string;
  /** Only groups with rows (NEU-1467), in `UPDATE_GROUPS` order. */
  groups: G[];
}

/**
 * One day laid out as it renders, top to bottom: follow blocks, their update groups, and each
 * group's rows already grouped and sorted. The renderer draws exactly this and the poster strip
 * walks exactly this (D-1533.2), so the strip cannot drift from the rows under it. Holds only what
 * renders — no empty block or group.
 */
export interface DayLayout<G extends GroupLayout = GroupLayout> {
  blocks: BlockLayout<G>[];
}

/** A day's film groups. `fold` says whether they fold, as All updates' do: then each shows its
 *  first rows by the shipped rule (`foldShown`), except In the news, which never folds. */
function filmGroups(items: FeedDayItem[], fold: boolean): FilmGroupLayout[] {
  return groupByUpdateGroup(items).map((group) => ({
    ...group,
    kind: "films",
    shown: fold && group.key !== "news" ? foldShown(group.rows.length) : group.rows.length,
  }));
}

/** An entity block's groups (D-4): a role in Cast and crew changes, a company or collection in
 *  Studio and franchise changes, a cancellation in Film updates. An entity with updates in two
 *  groups has a row in each. */
function entityGroups(items: FeedDayItem[]): EntityGroupLayout[] {
  return groupByUpdateGroup(items)
    .map(({ rows, ...heading }) => ({
      ...heading,
      kind: "entities" as const,
      rows: groupByEntity(rows),
    }))
    .filter((group) => group.rows.length > 0);
}

/**
 * The global feed's day: one Films block over every row. Never routed through
 * `groupByFollowBlock` — the feed has no follows, so a `via` there (a backend that one day sent
 * one) must not sprout entity blocks on it; every row is a film row whatever it carries.
 *
 * Every group but In the news folds to its first five films (NEU-3084 D-1): the five the API
 * sent first, so the fold never picks its own.
 */
export function layoutFeedDay(items: FeedDayItem[]): DayLayout<FilmGroupLayout> {
  const groups = filmGroups(items, true);
  return {
    blocks: groups.length > 0 ? [{ key: "films", label: FOLLOW_BLOCK_LABELS.films, groups }] : [],
  };
}

/**
 * The timeline's day: its rows by follow block (FB-1), each block in update groups. Films lays
 * them out as the feed does; People, Studios and Franchises merge rows per entity (FB-3) within
 * each group (D-4). Nothing folds: My feed holds only what the reader follows (NEU-3084 D-4).
 */
export function layoutTimelineDay(items: FeedDayItem[]): DayLayout {
  return {
    blocks: groupByFollowBlock(items).flatMap(({ key, label, items: blockItems }) => {
      const groups: GroupLayout[] =
        key === "films" ? filmGroups(blockItems, false) : entityGroups(blockItems);
      return groups.length > 0 ? [{ key, label, groups }] : [];
    }),
  };
}

function groupFilms(group: GroupLayout, folded: boolean): FeedDayItem[] {
  if (group.kind === "entities") return group.rows.flatMap((row) => row.lines.map((l) => l.item));
  const rows = folded ? group.rows.slice(0, group.shown) : group.rows;
  return rows.map((row) => row.item);
}

/**
 * Every film row and entity line of a day, in the order the reader meets them: block by block,
 * group by group, row by row, line by line. A film met twice is listed twice, so this matches the
 * rendered film links one to one.
 *
 * With `folded`, only the rows each group shows while folded (NEU-3084 D-6): what a reader sees
 * before opening anything. The rows behind a fold are still rendered, only hidden, so without it
 * this still matches every film link in the page.
 */
export function filmsInReadingOrder(day: DayLayout, folded = false): FeedDayItem[] {
  return day.blocks.flatMap((block) => block.groups.flatMap((g) => groupFilms(g, folded)));
}

/**
 * The films the day's poster strip shows: each film with a poster once, at its first appearance
 * in reading order (D-1533.1), at most `limit` of them. The strip has no order of its own —
 * whatever rearranges the groups rearranges it. On the feed, news-backed films lead only
 * because In the news comes first; on the timeline a Films-block film leads a People-block one.
 *
 * De-duplicated by `film_ref`: one film arrives as several rows (two groups, two reaches).
 * Films without a poster are skipped rather than held as blanks. Pure, so SSR and client agree.
 *
 * Only films that show while folded count (NEU-3084 D-6): a poster for a film behind a "Show
 * all" button would link to a row the reader cannot see. The strip never reads whether a group
 * is open, so opening one does not change it, and the server render and first client paint
 * agree (UX-5).
 */
export function dayPosterLeads(day: DayLayout, limit = MAX_DAY_POSTERS): FeedDayItem[] {
  const seen = new Set<string>();
  const leads: FeedDayItem[] = [];
  for (const item of filmsInReadingOrder(day, true)) {
    if (leads.length === limit) break;
    if (!item.poster_path || seen.has(item.film_ref)) continue;
    seen.add(item.film_ref);
    leads.push(item);
  }
  return leads;
}
