# NEU-3459 — Split the sitemap into an index of files of at most 50,000 URLs

**Ticket:** NEU-3459 · **Project:** bl: Maintenance (no project spec) · **Blocks:** NEU-3460
(the Search Console validation) · **Related:** NEU-3080 (done) · **ADR:** none added

Written by `/personal:planit NEU-3459` on 2027-01-01, from an interview with Tom. Where this file
and the ticket differ, this file governs. The ticket's Solution and Definition of done were
brought into line with it the same day. They had differed in three places: the child files are
addressed by a query string on `/sitemap.xml`, not by routes of their own (D-1); the API lists the
calendar addresses and the frontend injects nothing (D-3); and films are numbered like every other
section (D-2).

## Problem

`https://backlotter.com/sitemap.xml` is one `<urlset>` of 147,538 URLs. The sitemap protocol
allows 50,000 in one file, and Google documents the same limit. A file over it is likely rejected
or mostly ignored, so the pages the sitemap exists to announce may not be reaching search engines
through it.

**Evidence.** Fetched on 2027-01-01: 11,405,129 bytes, 4.6 s to the first byte, 147,538 `<loc>`
entries and no URL twice.

| Section | URLs |
|---|---|
| root | 1 |
| calendar | 2 |
| film | 3,262 |
| person | 131,604 |
| studio | 12,056 |
| franchise | 613 |

`src/upmovies/public/sitemap.py` renders every row into one `<urlset>`. What Google does with the
file today is asserted, not measured: there is no Search Console reading (NEU-3460 takes it).

## What is already built

- **API.** `GET /sitemap.xml` (`routers/public.py:366`) reads `service.get_sitemap_films` and
  `service.get_sitemap_entities` (`public/service.py:1340`, `:1404`) and hands both lists to
  `render_sitemap`. The route is outside the `public` rate-limit bucket on purpose
  (`routers/public.py:30`), and `tests/integration/routers/test_rate_limit.py:252` holds that.
- **Which pages are listed** is settled and does not change: a film with a visible, summarized
  event for everyone; an entity with a film in reach (EF-17), ordered by its integer id; a person
  TMDB has deleted is left out. Films carry `lastmod`, entities carry none, for the reasons in
  `get_sitemap_entities`' docstring.
- **Frontend.** `routes/sitemap.ts` fetches the API's file unsigned, adds `/calendar` and
  `/calendar/at-home` with `injectFeRoutes`, which looks for `</urlset>`, and answers with
  `Cache-Control: public, max-age=3600`. `routes/robots.ts` names `<origin>/sitemap.xml`.
- **The queries are cheap.** Timed in production on 2027-01-01, in a read-only transaction:

  | Query | All rows | Count | One 50,000 slice |
  |---|---|---|---|
  | people (131,604) | 0.5 s | 265 ms | 175 to 265 ms |
  | studios (12,056) | 30 ms | 20 ms | 30 ms |
  | franchises (613) | 5 ms | 6 ms | 6 ms |
  | films (3,262) | 29 ms | 20 ms | 30 ms |

  The 4.6 s the live file takes is mostly rendering and moving 11 MB, so slicing in SQL with
  `OFFSET` and `LIMIT` needs no cache and no new index.
- **Cloudflare.** The "Bot burst challenge" rule (NEU-3080) matches paths starting `/person/` or
  `/studio/`. `/sitemap.xml` is not challenged, with or without a query string. The Worker is the
  origin, so no Cache Rule sees these responses and nothing can cache one file under another's
  query string.

## Decisions

**D-1. A child file is `/sitemap.xml?file=<section>-<n>`,** on the API and on the site alike. The
index stays at `/sitemap.xml` with no query.

The protocol says a sitemap's location decides which URLs it may list: a file under `/sitemaps/`
may list only URLs under `/sitemaps/`. Google waives that for a sitemap submitted through Search
Console and does not say whether the waiver reaches the children of a submitted index. A file at
the root can list the whole site, so that is where the children go. React Router cannot route a
root-level name such as `/sitemap-people-1.xml` with a parameter: a parameter must be a whole
path segment (`compilePath`, react-router 8.5.5). The query string keeps the children at the root
on the one route that exists. Neither sitemaps.org nor Google's pages mention a query string in a
child sitemap's address, for or against; the protocol's own `<loc>` examples carry one. Whether
Google accepts these addresses is read in NEU-3460, and D-9 says why a change would be cheap.

`file` is the only parameter. The name has no `&`, so a `<loc>` needs no entity beyond what
`escape` already does.

**D-2. Five sections, each numbered from 1:** `pages`, `films`, `people`, `studios`,
`franchises`. The grammar is `^(pages|films|people|studios|franchises)-([1-9][0-9]{0,3})$`, so each
file has exactly one name (`people-01` and `people` are not names). Four digits is 500 million
URLs a section; a longer number would pass what Postgres takes as an offset and answer 500.

- `pages-1` holds the static addresses (D-3). There is no `pages-2`.
- `films-n` holds film pages with `lastmod`, ordered by `Film.tmdb_id`. Today's order is
  `Film.slug`, which is nullable and so not a total order; `tmdb_id` is unique and not null.
- `people-n`, `studios-n` and `franchises-n` hold entity pages with no `lastmod`, ordered by the
  entity's id as now.

File `n` is rows `(n - 1) × 50,000` up to `n × 50,000` of its section in that order, read with
`OFFSET` and `LIMIT`. A URL stays in the same file for as long as the rows ahead of it do. It can
move to a neighbouring file when an entity with a lower id enters or leaves reach, which costs a
crawler nothing: it reads every file the index names.

Films are numbered although they fit in one file today (3,262), so the day they pass 50,000
changes no address and needs no code.

**D-3. The API lists the root and both calendar addresses,** in `pages-1`: `/`, `/calendar`,
`/calendar/at-home`, in that order, with no `lastmod`. The frontend becomes a plain proxy and
`injectFeRoutes` is deleted. The API already writes every other frontend path, and a string
search for `</urlset>` is what would have dropped these two without an error. A public page that
should be listed later is one line in the API's list. ADR-0027's "its own title and sitemap
entry" for `/calendar/at-home` still holds; only who writes the entry changes.

**D-4. The index names exactly the files that have rows.** `GET /sitemap.xml` counts each section
with the same statement its slices use and renders a `<sitemapindex>`: `pages-1` first, then for
each of films, people, studios and franchises, `ceil(count / 50,000)` entries. A section with no
rows has no entry. Each `<loc>` is `{PUBLIC_BASE_URL}/sitemap.xml?file=<name>`. No `<lastmod>` on
an index entry: it is optional, and there is no true value to give for an entity file.

Today that is 7 files: `pages-1`, `films-1`, `people-1` to `people-3`, `studios-1`,
`franchises-1`.

**D-5. The limit is one constant that cannot be passed silently.** `SITEMAP_MAX_URLS = 50_000` in
`public/sitemap.py` is the slice size and the renderer's ceiling: the function that renders a
`<urlset>` raises `ValueError` when handed more rows than that. A mistake that puts too many URLs
in a file is then a 500 in Bugsink, not a file search engines drop. The code reads the constant
at call time (the module attribute, never a default argument), so a test can lower it.

**D-6. What answers 404, and what it costs.**

| Request | Answer |
|---|---|
| `file` absent | the index |
| `file` present and not matching D-2's grammar, `file=` included | 404, no database read |
| `pages-n` with `n > 1` | 404, no database read |
| a slice with no rows | 404, after one read |
| anything else | 200 with a `<urlset>` |

The 404 is FastAPI's `HTTPException`. The route stays outside the `public` bucket with no change,
because it is the same route. The dearest unmetered request is one people slice, 265 ms, against
today's 0.5 s for the whole read.

**D-7. The frontend forwards `file` and nothing else.** `routes/sitemap.ts` reads `file` from the
request's query, fetches `{API_BASE_URL}/sitemap.xml` with that one parameter when it is present,
and passes the body through untouched (`upstream.body`, no `text()`: nothing edits it any more).

- Upstream `200`: `200`, `Content-Type: application/xml; charset=utf-8`,
  `Cache-Control: public, max-age=3600`, as now.
- Any other upstream status: that status, `text/plain`, a short body, and no `Cache-Control`.
  Today an upstream error is passed on as XML with the one-hour header; a 404's JSON body must not
  be labelled XML.
- The API unreachable: the `503` it answers today, unchanged.

Unsigned, as now. `routes.ts` and `routes/robots.ts` do not change.

**D-8. Nothing lost is proven by a set comparison, not a count.** The single file is saved just
before the merge. After the deploy, `scripts/check_sitemap.sh` fetches the index and every file
it names and compares the whole set of URLs with the saved file (criterion 9). The check has to
be fed the old file because the deploy removes it, and the entity list changes with the date and
the daily run, so a file saved on another day would not match.

**D-9. No `CONTEXT.md` entry and no ADR.** "Sitemap index" and "sitemap" are the protocol's own
words, used here as the protocol uses them, and the glossary has no sitemap term to collide with.
The address scheme is cheap to change later (the index is the only thing that names a child), so
D-1's reasoning lives here and in a comment on the route.

## Rejected

- **Routes of their own for the child files** (the ticket's first shape). `/sitemaps/people-1.xml`
  is the simplest code and rests on a waiver Google does not spell out. `/sitemap-people-1.xml`
  needs a regex in `workers/app.ts` ahead of React Router, which puts the proxy in two places.
- **Files by id range** (file `n` holds ids in one fixed range), so a URL never moves. TMDB person
  ids are sparse: a range narrow enough to guarantee 50,000 makes over a hundred mostly empty
  files, and a wider one guarantees nothing.
- **A fixed number of files by `id % N`.** No count query, but a bucket can pass 50,000 with no
  new file to take the overflow, which is the fault being fixed.
- **Caching the full list in the process** and slicing it in Python. The reads are 6 to 265 ms.
- **Keeping the calendar injection,** into `pages-1` or into `films-1`. See D-3; into `films-1` it
  would also put that file 2 over the limit on the day it fills.
- **A lower slice size** for headroom. 50,000 URLs is about 3.9 MB against a 50 MB limit, and
  nothing is added to a file after the API renders it.
- **Listing fewer people,** and **compressing the file:** rejected on the ticket.
- **Comparing counts after the deploy against SQL only.** It shows the slices cover the query,
  not that the query still returns what the old file held.

## Changes

Backend:

- `src/upmovies/public/sitemap.py`: `SITEMAP_MAX_URLS`; the section names and a parser for
  `file` that returns the section and number or `None`; `render_sitemap_index(base_url, counts)`;
  a `<urlset>` renderer for the static pages, one for films and one for entities, each refusing
  more than `SITEMAP_MAX_URLS` rows (D-5). `render_sitemap` goes.
- `src/upmovies/public/service.py`: each section's statement is built once and used for both its
  count and its slice, so the two cannot drift. `get_sitemap_counts(session)`;
  `get_sitemap_films(session, *, offset, limit)`; entity slices per section, `offset` and `limit`
  the same way. The in-reach and visibility clauses are untouched. Films order by `tmdb_id`.
- `src/upmovies/routers/public.py`: `get_sitemap` takes `file: str | None`, branches as D-6, and
  still calls `_release(session)` once, after its last read. The comment at line 30 gains one
  sentence on why the children are a query string (D-1).

Frontend:

- `src/routes/sitemap.ts`: D-7. `injectFeRoutes` and its tests are deleted.

Script:

- `scripts/check_sitemap.sh` (new, run on the host, `curl` and coreutils only, as
  `scripts/bench_load.sh` runs on the host). `scripts/check_sitemap.sh [saved-file]`, base URL
  from `SITEMAP_BASE`, default `https://backlotter.com`. It exits non-zero unless: the index is a
  `<sitemapindex>`; every `<loc>` in it answers `200` with a `<urlset>`; no file holds more than
  50,000 `<loc>`; no URL appears twice across all files. It prints the count per file and per
  path prefix (root, calendar, film, person, studio, franchise). Given a saved file, it also
  prints that file's counts per prefix, the URLs only in the saved file and the URLs only in the
  new files, and exits non-zero if either list has anything but `/film/` addresses.

Docs:

- `CLAUDE.md`: the unsigned-loader sentence (`sitemap.ts`, line 312) and the public route list
  say the sitemap is an index whose child files are `?file=<section>-<n>`.
- `AGENTS.md`: *Frontend* and the `public/` line say the same, and name
  `scripts/check_sitemap.sh`.

No migration, no setting, no new dependency.

## Acceptance criteria

Each is checked in one sitting. Nothing here waits on a schedule.

1. The index lists `pages-1` and then `ceil(count / 50,000)` files per section, skips a section
   with no rows, and writes each `<loc>` as `{base}/sitemap.xml?file=<name>`. The parser accepts
   D-2's names and refuses `people`, `people-0`, `people-01`, `nope-1` and the empty string.
   `pages-1` renders `/`, `/calendar` and `/calendar/at-home`. A film row carries `lastmod` and an
   entity row none. A renderer handed 50,001 rows raises.
   *`task test -- tests/unit/public/test_sitemap.py`: counts of 0, 1, 50,000, 50,001 and 131,604
   give 0, 1, 1, 2 and 3 files.*
2. With `SITEMAP_MAX_URLS` lowered to 2 and five people in reach: the index names `people-1` to
   `people-3`; the three files hold 2, 2 and 1 URLs in id order; together they hold each of the
   five once; `people-4` answers 404.
   *`tests/integration/routers/test_public_sitemap.py`, run as
   `task test -- tests/integration/routers` (one integration file alone errors).*
3. Across the index and every file it names, `/`, `/calendar` and `/calendar/at-home` each appear
   exactly once, all in `pages-1`. *The same file.*
4. `?file=nope-1`, `?file=people-0`, `?file=pages-2`, `?file=` and a section with no rows
   (`?file=franchises-1` with no franchise in reach) answer 404, and that section is absent from
   the index. *The same file.*
5. The existing behaviour holds, each test now reading the file its rows belong to: films with a
   visible event and not others, `lastmod` a valid date, the overridden base URL, entities in
   reach and not others, a deleted person left out, follower-only cards ignored.
   *The same file; every existing test in it survives with its assertion unchanged.*
6. With the `public` bucket spent, `/sitemap.xml` and `/sitemap.xml?file=pages-1` both answer
   `200`. *`tests/integration/routers/test_rate_limit.py`.*
7. The loader passes an index through byte for byte; forwards `file` and drops any other
   parameter; answers an upstream 404 with 404 and no `Cache-Control`; and still answers `503`
   when the API is unreachable. *`task fe:test -- src/routes/sitemap.test.ts`.
   `robots.test.ts` passes unchanged.*
8. The pre-commit hook passes: backend suite, lint, typecheck, and the frontend's three.
9. After both deploys, from the kumadrome terminal:

   ```bash
   cd /home/claude/code/backlotter && scripts/check_sitemap.sh /home/claude/neu-3459-sitemap-before.xml
   ```

   *Exits 0. It prints 7 files or more, none over 50,000, no URL twice, and both difference lists
   empty or holding only `/film/` addresses. A film address in either list is one an hourly run
   added or removed between the save and the check; there should be a handful at most. The
   per-prefix counts for root, calendar, person, studio and franchise equal the saved file's.*
   This one command covers the ticket's first three boxes. While either deploy is still out it
   fails, on "not a sitemapindex" or "not a urlset": run it again a few minutes later.
10. Film entries carry `lastmod` and entity entries none, in production:

    ```bash
    curl -s 'https://backlotter.com/sitemap.xml?file=films-1' | grep -c '<lastmod>'
    curl -s 'https://backlotter.com/sitemap.xml?file=people-1' | grep -c '<lastmod>'
    ```

    *The first prints the film count criterion 9 printed; the second prints `0`.*
11. `robots.txt` still names the index:

    ```bash
    curl -s https://backlotter.com/robots.txt | grep -c '^Sitemap: https://backlotter.com/sitemap.xml$'
    ```

    *Prints `1`.*
12. `CLAUDE.md` and `AGENTS.md` describe the index, the `?file=` addresses and the check script.
    *Read in the PR.*

## Manual steps

**Before the merge** (one command, on kumadrome, in the minutes before merging; `/mergeit` or
whoever merges runs it first):

1. Save the single file:

   ```bash
   curl -sf -o /home/claude/neu-3459-sitemap-before.xml https://backlotter.com/sitemap.xml && grep -o '<loc>' /home/claude/neu-3459-sitemap-before.xml | wc -l
   ```

   Expected: a number near 147,500. If it prints nothing or a number under 100,000, stop: do not
   merge on a bad save.

**After the merge** (walked with `/finishit`):

2. Wait for both deploys: the API on vm-01 and the Worker through Workers Builds.
3. Criteria 9, 10 and 11.
4. Delete `/home/claude/neu-3459-sitemap-before.xml`.

No migration, no setting to change, no restart beyond the deploys the merge starts.

## Out of scope

- **Which pages are listed.** The sets are the ones EF-17 and the film query define. `/feed` is
  not listed today, whatever the comment at `components/layout/nav-items.ts:70` says, and this
  ticket does not add it.
- **`lastmod` on entity rows or on index entries.**
- **Whether Google reads the index and how much of it is indexed.** That needs Google's
  processing time and is NEU-3460, whose description opens `**Validates:** NEU-3459`. Nothing
  here is moved to it beyond what it already holds.
- **Bing Webmaster Tools,** and pinging any search engine about the new files.
- **The response's size or speed** beyond what the split gives. No compression, no streaming
  render, no cache.

## Known limits

- **The two deploys land minutes apart.** With the new API and the old Worker, a child address
  answers with the index, because the old loader ignores the query. With the new Worker and the
  old API, every address answers with the old single file, less the two calendar addresses. A
  crawler that fetches inside that window reads a wrong file once. Criterion 9 fails until both
  are out, which is also how to tell.
- **The index and a child are separate requests.** If a section shrinks across a 50,000 boundary
  between them, the last file the index named answers 404 once. If it grows across one, the new
  file is not named until the index is fetched again, up to an hour later under the
  `Cache-Control` header.
- **A URL can move between neighbouring files** from one day to the next (D-2). Search Console's
  per-file counts will drift by a few for that reason.
- **The route is unmetered,** as it is today. An address with a made-up `file` costs one regex; a
  real one costs at most one read of 265 ms.

References: Linear NEU-3459, NEU-3460, NEU-3080; `docs/adr/0027-calendar-views-are-paths.md`;
`docs/specs/2026-06-23-neu-307-seo-primitives-design.md` (why the frontend proxies);
<https://www.sitemaps.org/protocol.html>;
<https://developers.google.com/search/docs/crawling-indexing/sitemaps/large-sitemaps>;
<https://developers.google.com/search/docs/crawling-indexing/sitemaps/build-sitemap>.
