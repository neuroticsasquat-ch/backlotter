import type {
  CalendarResponse,
  CollectionDetail,
  CollectionSearchItem,
  CompanyDetail,
  CompanySearchItem,
  EntityEventsPage,
  EntitySearchResponse,
  FeedDayResponse,
  FilmDetail,
  FilmIndexResponse,
  PersonDetail,
  PersonSearchItem,
  PopularPeopleResponse,
  SignupPolicy,
} from "./types";
import type { CalendarKind } from "@/lib/calendar";

/**
 * Extra request headers. SSR loaders pass the signing headers from `lib/ssr-origin.ts` so the
 * backend rate limiter keys on the visitor rather than on the Worker's egress IP (NEU-1344 §4);
 * browser-side callers omit them.
 */
type ExtraHeaders = { headers?: Record<string, string> };

/**
 * One request URL, from a base that may be absolute or relative.
 *
 * Both spellings are real and neither is a mistake. SSR loaders get the absolute
 * `API_BASE_URL` Worker binding; the browser gets the build-time `VITE_API_BASE_URL`, which in
 * dev is **`/api`** so that requests go same-origin through Vite's proxy — the thing that keeps
 * the session cookie and the CSRF header behaving in dev exactly as they do in prod.
 *
 * `new URL(path, base)` cannot take the relative one: it throws `TypeError` on `("/films/search",
 * "/api")`, before any request is made, which is how this silently killed search and both
 * "View more" buttons in dev for as long as it did (NEU-1421). And resolving the *path*
 * against an origin is not a fix either — `new URL("/films/search", "http://host/api")` drops
 * the `/api`, because an absolute path replaces the base's path.
 *
 * So: concatenate base and path the way `api/client.ts` does, then resolve the whole thing.
 * `globalThis.location` is undefined in the Workers runtime, which is fine there — the
 * concatenated string is already absolute, so the second argument goes unused.
 */
function apiUrl(baseUrl: string, path: string): URL {
  return new URL(`${baseUrl.replace(/\/$/, "")}${path}`, globalThis.location?.origin);
}

/** How long to wait before retrying when the API's overload answer names no usable delay. The
 *  backend's own constant (`Retry-After: 5`, NEU-2271 D-2271.4). */
export const DEFAULT_RETRY_AFTER_SECONDS = 5;

/** The exception type Sentry reports an {@link ApiOverloadedError} under. Set by hand rather
 *  than left to the class, whose name a minified build rewrites; `lib/sentry.ts` matches on it. */
export const API_OVERLOADED_ERROR_NAME = "ApiOverloadedError";

/**
 * The API shed this request under load (NEU-2271 D-2271.4): a 503 whose body is
 * `{"detail": "overloaded", "retry_after": 5}`. Expected during a burst and over in seconds, so
 * the SSR loaders render it as a "busy, try again" page with the same 503 (`lib/overload.ts`)
 * and neither Sentry SDK reports it (`lib/sentry.ts`).
 */
export class ApiOverloadedError extends Error {
  readonly retryAfter: number;

  constructor(path: string, retryAfter: number) {
    super(`GET ${path} shed: API overloaded, retry after ${retryAfter}s`);
    this.name = API_OVERLOADED_ERROR_NAME;
    this.retryAfter = retryAfter;
  }
}

/** The exception type Sentry reports an {@link ApiUnavailableError} under, hand-set for the same
 *  reason as {@link API_OVERLOADED_ERROR_NAME}; `lib/sentry.ts` groups on it. */
export const API_UNAVAILABLE_ERROR_NAME = "ApiUnavailableError";

/** The statuses a proxy answers with when no API is behind it: Traefik's 502, 503 and 504
 *  (NEU-2284), and Cloudflare's 520 to 524 for an origin it cannot reach (NEU-3044). Not 525 or
 *  526, a certificate Cloudflare rejects, which needs fixing rather than waiting out. */
const UNAVAILABLE_STATUSES = new Set([502, 503, 504, 520, 521, 522, 523, 524]);

/**
 * The API could not be reached (NEU-2284): a 502, 503 or 504 that is not its own `overloaded`
 * answer, or a Cloudflare 520 to 524 (NEU-3044). Traefik sends the first when the backend is out
 * of rotation: a 503 "no available server", or a 502 when the connection is refused or reset.
 * Cloudflare, which proxies the API, sends the second when it cannot reach Traefik at all. Unlike {@link ApiOverloadedError} this is a
 * real outage, so it is still reported, but `lib/sentry.ts` gives every one of them the same
 * fingerprint per status: the message names the path, and Bugsink would otherwise file one issue
 * per URL a crawl touched. The SSR loaders render it as the busy page too (`lib/overload.ts`).
 */
export class ApiUnavailableError extends Error {
  readonly status: number;

  constructor(path: string, status: number) {
    super(`GET ${path} failed: ${status}`);
    this.name = API_UNAVAILABLE_ERROR_NAME;
    this.status = status;
  }
}

/** The exception type Sentry reports an {@link ApiRateLimitedError} under, hand-set for the same
 *  reason as {@link API_OVERLOADED_ERROR_NAME}; `lib/sentry.ts` drops on it. */
export const API_RATE_LIMITED_ERROR_NAME = "ApiRateLimitedError";

/**
 * The API rate-limited this visitor (NEU-2322): its per-IP `public` bucket (NEU-1344) is spent,
 * and the 429 body says how long for, `{"detail": "rate_limited", "bucket": …, "retry_after": N}`.
 * SSR requests are signed, so the bucket is the visitor's own, and every burst so far has been
 * one scraper throttled for under a minute. That is the limiter working, not a fault: the SSR
 * loaders answer the visitor with the same 429 (`lib/overload.ts`) and neither Sentry SDK
 * reports it (`lib/sentry.ts`).
 */
export class ApiRateLimitedError extends Error {
  readonly retryAfter: number;

  constructor(path: string, retryAfter: number) {
    super(`GET ${path} rate limited, retry after ${retryAfter}s`);
    this.name = API_RATE_LIMITED_ERROR_NAME;
    this.retryAfter = retryAfter;
  }
}

/** A JSON error body's `detail` and `retry_after`, or nothing when the body is not JSON. */
async function errorBody(res: Response): Promise<{ detail?: unknown; retry_after?: unknown }> {
  return (
    ((await res.json().catch(() => null)) as { detail?: unknown; retry_after?: unknown }) ?? {}
  );
}

/** The body's `retry_after` as whole seconds, or {@link DEFAULT_RETRY_AFTER_SECONDS} when it
 *  names no usable delay. */
function retryAfterSeconds(retryAfter: unknown): number {
  return typeof retryAfter === "number" && Number.isFinite(retryAfter) && retryAfter > 0
    ? Math.ceil(retryAfter)
    : DEFAULT_RETRY_AFTER_SECONDS;
}

/**
 * The error a fetcher throws for a non-OK response it has no answer of its own for.
 *
 * A 429 is {@link ApiRateLimitedError}; a 503 that says `overloaded` is
 * {@link ApiOverloadedError}; any other 502, 503 or 504, or a Cloudflare 520 to 524, is
 * {@link ApiUnavailableError};
 * everything else is a plain, reported `Error`. The delay is read from the body rather than the
 * `Retry-After` header because the browser cannot see that header on a cross-origin response;
 * the two carry the same value.
 */
async function responseError(res: Response, path: string): Promise<Error> {
  if (res.status === 429) {
    return new ApiRateLimitedError(path, retryAfterSeconds((await errorBody(res)).retry_after));
  }
  if (res.status === 503) {
    const body = await errorBody(res);
    if (body.detail === "overloaded") {
      return new ApiOverloadedError(path, retryAfterSeconds(body.retry_after));
    }
  }
  if (UNAVAILABLE_STATUSES.has(res.status)) return new ApiUnavailableError(path, res.status);
  return new Error(`GET ${path} failed: ${res.status}`);
}

/**
 * Fetch a film's public detail from the no-auth backend. The base URL is injected by the
 * caller (the SSR loader reads it from the Worker env), so this stays pure and runs in the
 * Workers runtime and under test. No credentials/CSRF — the public API is unauthenticated.
 * Returns null on 404; throws on any other non-OK response.
 */
/** Fetch a film by URL ref. A legacy slug, a bare id, or a stale decorative half all resolve;
 *  the returned `ref` is the canonical one, which the caller redirects to. */
export async function getFilm(
  baseUrl: string,
  ref: string,
  { headers }: ExtraHeaders = {},
): Promise<FilmDetail | null> {
  const res = await fetch(apiUrl(baseUrl, `/films/${encodeURIComponent(ref)}`), {
    headers: { Accept: "application/json", ...headers },
  });
  if (res.status === 404) return null;
  if (!res.ok) throw await responseError(res, `/films/${encodeURIComponent(ref)}`);
  return (await res.json()) as FilmDetail;
}

/** Fetch a person by URL ref (NEU-1418). Resolves on the ref's leading id like the film
 *  fetcher, so a bare id or a stale decorative half both reach the person and the returned
 *  `ref` is the canonical one the caller redirects to. Null on 404 — an unknown id, or one
 *  TMDB has since deleted. */
export async function getPerson(
  baseUrl: string,
  ref: string,
  { headers }: ExtraHeaders = {},
): Promise<PersonDetail | null> {
  const res = await fetch(apiUrl(baseUrl, `/people/${encodeURIComponent(ref)}`), {
    headers: { Accept: "application/json", ...headers },
  });
  if (res.status === 404) return null;
  if (!res.ok) throw await responseError(res, `/people/${encodeURIComponent(ref)}`);
  return (await res.json()) as PersonDetail;
}

/** Fetch a studio by URL ref (NEU-1428). `company` in the URL and in the code, "Studio" on
 *  screen (EF-19). Resolves on the ref's leading id like the person fetcher, and the returned
 *  `ref` is the canonical one the caller redirects to. Null on 404. */
export async function getCompany(
  baseUrl: string,
  ref: string,
  { headers }: ExtraHeaders = {},
): Promise<CompanyDetail | null> {
  const res = await fetch(apiUrl(baseUrl, `/companies/${encodeURIComponent(ref)}`), {
    headers: { Accept: "application/json", ...headers },
  });
  if (res.status === 404) return null;
  if (!res.ok) throw await responseError(res, `/companies/${encodeURIComponent(ref)}`);
  return (await res.json()) as CompanyDetail;
}

/** Fetch a franchise by URL ref (NEU-1428). The backend spells a franchise `collection` —
 *  TMDB's word for it — so the path is `/collections/{ref}` while the route it feeds is
 *  `/franchise/:ref`. Otherwise {@link getCompany}, down to the 404 and the canonical ref. */
export async function getCollection(
  baseUrl: string,
  ref: string,
  { headers }: ExtraHeaders = {},
): Promise<CollectionDetail | null> {
  const res = await fetch(apiUrl(baseUrl, `/collections/${encodeURIComponent(ref)}`), {
    headers: { Accept: "application/json", ...headers },
  });
  if (res.status === 404) return null;
  if (!res.ok) throw await responseError(res, `/collections/${encodeURIComponent(ref)}`);
  return (await res.json()) as CollectionDetail;
}

/** How many cards an entity page's Recent activity section asks for at a time: 100, the API's
 *  maximum, so "Show all" opens everything in place on all but the busiest pages (NEU-3070
 *  D-6). The loader and "Load more" both ask for it, so every page spans the same. */
export const ENTITY_EVENTS_PAGE_SIZE = 100;

/** What a loader hands the Recent activity section when the events route did not resolve while
 *  the entity's own did. A page with no cards is a normal page, so the skew reads as an empty
 *  stream rather than an error. Frozen and shared by the three loaders; it is never written. */
export const EMPTY_ACTIVITY: EntityEventsPage = Object.freeze({ items: [], next_cursor: null });

/** Which entity's cards to read, in the follow graph's vocabulary — the same word the button
 *  on the page posts as `entity_type`. The route paths differ from all three: a franchise's
 *  cards come from `/collections` (EF-19). */
export type EntityEventsKind = "person" | "company" | "franchise";

const ENTITY_EVENTS_PATH: Record<EntityEventsKind, string> = {
  person: "/people",
  company: "/companies",
  franchise: "/collections",
};

/**
 * One page of an entity's own attach, detach and `canceled` cards (EF-18).
 *
 * One kind-keyed fetcher rather than three exports, mirroring the backend's single
 * `_entity_events` handler: the page size, the cursor and the 404 are one contract for all
 * three, and three copies here would be three places to change when it moves.
 *
 * Null on 404, like the detail fetchers — the events route 404s on the same terms as the
 * entity's own, tombstones included. Takes `headers` because an SSR loader fetches the first
 * page (signed, NEU-1344 §4) and `signal` because the browser pages the rest.
 */
export async function getEntityEvents(
  baseUrl: string,
  kind: EntityEventsKind,
  ref: string,
  {
    limit = ENTITY_EVENTS_PAGE_SIZE,
    cursor,
    headers,
    signal,
  }: { limit?: number; cursor?: string | null; signal?: AbortSignal } & ExtraHeaders = {},
): Promise<EntityEventsPage | null> {
  const path = `${ENTITY_EVENTS_PATH[kind]}/${encodeURIComponent(ref)}/events`;
  const url = apiUrl(baseUrl, path);
  url.searchParams.set("limit", String(limit));
  if (cursor) url.searchParams.set("cursor", cursor);
  const res = await fetch(url, { headers: { Accept: "application/json", ...headers }, signal });
  if (res.status === 404) return null;
  if (!res.ok) throw await responseError(res, path);
  return (await res.json()) as EntityEventsPage;
}

/** No `headers` option: search runs only from the browser (the type-ahead in `SearchBox`), which
 *  already reaches the backend with the visitor's own IP. An SSR caller would need to add one. */
export async function getFilmSearch(
  baseUrl: string,
  q: string,
  {
    limit = 20,
    offset = 0,
    signal,
  }: { limit?: number; offset?: number; signal?: AbortSignal } = {},
): Promise<FilmIndexResponse> {
  const url = apiUrl(baseUrl, "/films/search");
  url.searchParams.set("q", q);
  url.searchParams.set("limit", String(limit));
  url.searchParams.set("offset", String(offset));
  const res = await fetch(url, { headers: { Accept: "application/json" }, signal });
  if (!res.ok) throw await responseError(res, "/films/search");
  return (await res.json()) as FilmIndexResponse;
}

/** The entity searches behind the "follow something" box (NEU-1350). Public, like film search
 *  and for the same reason — the film page's follow buttons and the onboarding grid render
 *  before anyone knows whether the visitor is entitled — so they go through these pure fetchers
 *  rather than `apiFetch`, and carry no credentials.
 *
 *  One builder for three endpoints that differ only in their path and item type: the backend
 *  answers the same `{items, total, limit, offset}` envelope for all three, and giving each its
 *  own copy of this function would mean three places to change when that envelope moves. */
function entitySearch<T>(path: string) {
  return async (
    baseUrl: string,
    q: string,
    {
      limit = 20,
      offset = 0,
      signal,
    }: { limit?: number; offset?: number; signal?: AbortSignal } = {},
  ): Promise<EntitySearchResponse<T>> => {
    const url = apiUrl(baseUrl, path);
    url.searchParams.set("q", q);
    url.searchParams.set("limit", String(limit));
    url.searchParams.set("offset", String(offset));
    const res = await fetch(url, { headers: { Accept: "application/json" }, signal });
    if (!res.ok) throw await responseError(res, path);
    return (await res.json()) as EntitySearchResponse<T>;
  };
}

export const getPeopleSearch = entitySearch<PersonSearchItem>("/people/search");
export const getCompaniesSearch = entitySearch<CompanySearchItem>("/companies/search");
export const getCollectionsSearch = entitySearch<CollectionSearchItem>("/collections/search");

/** The faces the onboarding grid offers (D-17): the most popular people who have a profile
 *  photo, capped rather than paged. Public like the searches above — step 2 of `/welcome`
 *  renders before the follow graph is read, and the endpoint has no auth of its own. */
export async function getPopularPeople(
  baseUrl: string,
  { limit = 30, signal }: { limit?: number; signal?: AbortSignal } = {},
): Promise<PopularPeopleResponse> {
  const url = apiUrl(baseUrl, "/people/popular");
  url.searchParams.set("limit", String(limit));
  const res = await fetch(url, { headers: { Accept: "application/json" }, signal });
  if (!res.ok) throw await responseError(res, "/people/popular");
  return (await res.json()) as PopularPeopleResponse;
}

/**
 * Fetch the per-(film, day) grouped public feed from the no-auth backend (NEU-364). The base URL is
 * injected by the caller (the SSR loader reads it from the Worker env), so this stays pure and runs
 * in the Workers runtime and under test. Always responds 200 (no 404 branch); throws on any non-OK.
 */
export async function getFeedGrouped(
  baseUrl: string,
  { limit = 50, offset = 0, headers }: { limit?: number; offset?: number } & ExtraHeaders = {},
): Promise<FeedDayResponse> {
  const url = apiUrl(baseUrl, "/feed/grouped");
  url.searchParams.set("limit", String(limit));
  url.searchParams.set("offset", String(offset));
  const res = await fetch(url, { headers: { Accept: "application/json", ...headers } });
  if (!res.ok) throw await responseError(res, "/feed/grouped");
  return (await res.json()) as FeedDayResponse;
}

/**
 * Fetch the release calendar (upcoming releases grouped by date) from the no-auth backend (NEU-408).
 * The base URL is injected by the caller (the SSR loader reads it from the Worker env), so this stays
 * pure and runs in the Workers runtime and under test. Always responds 200 (no 404 branch); throws
 * on any non-OK.
 */
export async function getCalendar(
  baseUrl: string,
  {
    kind,
    limit = 100,
    offset = 0,
    headers,
  }: { kind: CalendarKind; limit?: number; offset?: number } & ExtraHeaders,
): Promise<CalendarResponse> {
  const url = apiUrl(baseUrl, "/calendar");
  // Always sent: omitted, the backend answers with both kinds in one list (for older clients),
  // which no view on this side renders (D-1542.2).
  url.searchParams.set("kind", kind);
  url.searchParams.set("limit", String(limit));
  url.searchParams.set("offset", String(offset));
  const res = await fetch(url, { headers: { Accept: "application/json", ...headers } });
  if (!res.ok) throw await responseError(res, "/calendar");
  return (await res.json()) as CalendarResponse;
}

/** The signup policy (WL-17) for an SSR loader that has to know whether the subscription is on
 *  sale (SB-16). The browser reads the same route through `useSignupPolicy`. */
export async function getSignupPolicy(
  baseUrl: string,
  { headers }: ExtraHeaders = {},
): Promise<SignupPolicy> {
  const path = "/auth/signup-policy";
  const res = await fetch(apiUrl(baseUrl, path), {
    headers: { Accept: "application/json", ...headers },
  });
  if (!res.ok) throw await responseError(res, path);
  return (await res.json()) as SignupPolicy;
}
