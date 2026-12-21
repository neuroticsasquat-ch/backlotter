import type { FilmRow } from "@/api/types";

/**
 * What the two non-person entity pages differ by — which is only their vocabulary.
 *
 * `company` and `franchise` are what the follow graph keys on and what the payloads spell
 * (EF-19 keeps them in the code); "Studio" and "Franchise" are the only words the reader ever
 * sees. Both spellings live here so the route, its `meta`, its 404 copy and its follow button
 * cannot start disagreeing about which is which.
 */
export type EntityKind = "company" | "franchise";

export const ENTITY_NOUN: Record<EntityKind, string> = {
  company: "Studio",
  franchise: "Franchise",
};

/** An entity page's `upcoming` list, split where the page shows it (NEU-3070 D-4): the films with
 *  a date, today or later, and the films with no date, which the page lists under "No release
 *  date yet". The API sorts the undated ones last, furthest along first, so each half keeps the
 *  order it came in. `filmOf` reaches the row's film, bare on a studio or franchise page and
 *  under the credits on a person's. */
export function splitUndated<T>(
  upcoming: T[],
  filmOf: (item: T) => FilmRow,
): { dated: T[]; undated: T[] } {
  return {
    dated: upcoming.filter((item) => filmOf(item).headline_release !== null),
    undated: upcoming.filter((item) => filmOf(item).headline_release === null),
  };
}

/** How many films of each kind an entity page lists, which its `meta` description counts. */
export interface FilmCounts {
  /** Upcoming films with a date. */
  dated: number;
  recent: number;
  /** Films with no date yet. */
  undated: number;
}

/** {@link FilmCounts} of one entity page's two lists. */
export function filmCounts<T>(
  upcoming: T[],
  recent: T[],
  filmOf: (item: T) => FilmRow,
): FilmCounts {
  const { dated, undated } = splitUndated(upcoming, filmOf);
  return { dated: dated.length, recent: recent.length, undated: undated.length };
}

/** The description of a page whose only films have no date yet (NEU-3070 D-11): "3 films in the
 *  works from Blumhouse, with no release dates yet". `preposition` is "for" on a person's page.
 *  Null when the page has a dated film, which its own sentence counts, or no film at all. */
export function undatedDescription(
  counts: FilmCounts,
  preposition: "from" | "for",
  name: string,
): string | null {
  const { dated, recent, undated } = counts;
  if (dated > 0 || recent > 0 || undated === 0) return null;
  return undated === 1
    ? `1 film in the works ${preposition} ${name}, with no release date yet.`
    : `${undated} films in the works ${preposition} ${name}, with no release dates yet.`;
}

/**
 * The `meta` description for a studio or franchise page: how many films a follow would reach
 * right now.
 *
 * The person page's sentence in shape, because it answers the same question — the page exists
 * to show what following this thing would deliver, and the search result should say so rather
 * than repeat the name. Deliberately *not* shared with `routes/person.tsx`, which ends "and
 * every credit we track": that clause is about credits, which is the one thing a studio and a
 * franchise have none of. Two sentences because there are two things to say, not by oversight.
 *
 * It counts only the upcoming films with a date, because it says "with release dates" (NEU-3070
 * D-11). A page whose films all lack one says so instead ({@link undatedDescription}), and an
 * entity with neither falls back to naming what the page does list, rather than advertising a
 * zero.
 */
export function entityPageDescription(kind: EntityKind, name: string, counts: FilmCounts): string {
  const noun = ENTITY_NOUN[kind].toLowerCase();
  const { dated } = counts;
  if (dated > 0) {
    return `${dated} upcoming ${dated === 1 ? "film" : "films"} from ${name}, with release dates and what we know so far.`;
  }
  return (
    undatedDescription(counts, "from", name) ??
    `Release dates and recent releases from the ${noun} ${name}.`
  );
}
