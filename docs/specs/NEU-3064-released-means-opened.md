# NEU-3064 — A film reads Released from its opening day

**Ticket:** NEU-3064 · **Story:** NEU-3090 · **Project spec:** `bl-ux-audit-fixes-project-spec.md`
(UX-1, UX-3 to UX-7 apply) · **Builds on:** NEU-3063 (the `canceled` stage, merged) ·
**Blocked by:** nothing · **Related:** NEU-3083 (In development), which changes the same function ·
**ADRs:** 0002 (TMDB owns the status), 0024 (US market), 0029 (entity-page cache). None changes.

Written by `/personal:planit NEU-3064` on 2026-12-16, from an interview with Tom. Where this file
and the ticket differ, this file governs.

## Problem

A film's stage comes from its stored TMDB status alone, and that status is wrong at both ends of an
opening.

- **Too early.** TMDB marks a film Released after a premiere or an opening abroad. Dune: Part Three
  reads Released while our calendar opens it on 2026-12-18.
- **Never.** We stop refreshing a film once its primary release date passes (`in_play_clause`), so a
  status that had not turned by then is frozen. The Odyssey opened on 2026-07-17 and reads Wrapped.

**Evidence**, from the local catalog (13,339 films, last ingest run 2026-12-14), judged as of
2026-12-16:

| Films | Count |
|---|---|
| `Released`, first US theatrical date ahead | 16 |
| `Released`, no US theatrical date, own-country theatrical date ahead | 66 |
| Not `Released` or `Canceled`, first US theatrical date past | 34 |
| Not `Released` or `Canceled`, no US theatrical date, own-country date past | 78 |

The last two rows leave out films TMDB has deleted. No film in the third row is still refreshed.

## The rule

**D-1. A film's opening** is one date and one country:

1. the earliest **US** theatrical date, limited (2) or wide (3);
2. failing that, the earliest theatrical date in any of the film's **origin countries**;
3. failing that, none.

Premieres, digital, disc and TV never count, and neither does a date in a country that is neither
the US nor an origin country. The primary release date is never used.

**D-2. The stage**, first match wins:

| Case | Stage |
|---|---|
| Status `Canceled` | `canceled` |
| Opening on or before today | `released` |
| Opening ahead, status `Released` | `wrapped` |
| Anything else, including no opening | today's status mapping |

So a film with no opening keeps TMDB's word: streaming films and the 1,067 premiere-only films stay
Released.

**D-3. "Today" is the US Eastern calendar day** (`America/New_York`), for the stage and the opens
line only. Every other surface keeps its UTC day. Release dates are stored at midnight UTC and are
read as their UTC calendar date, as `headline_releases` does. Own-country openings use the Eastern
day too: one clock.

**D-4. The opens line.** The film page shows "Opens Dec 18, 2026" above the progress steps for every
film whose opening is ahead, whatever its stage, unless it is canceled. About 886 films today.

- It names the place, except when a film made in the US opens in the US: "Opens Dec 25, 2026 in
  Japan", "Opens Jan 29, 2027 in the US" (Maserati: The Brothers, Italian, already open at home).
- The year always shows, so the text never depends on the reader's clock (UX-5).
- It disappears on opening day, when the stage turns Released.

**D-5. The edge cache does not change.** A cached film page can turn up to an hour late.

## Rejected

- **Wide only.** A film that only gets a limited run would never open.
- **Treating premiere-only films as not released.** We stop refreshing them, so most would read
  Wrapped for good.
- **Always trusting TMDB without a US date.** 66 films would say Released above a list showing
  their opening still to come.
- **Correcting the stored status.** TMDB owns it (ADR-0002), and the sweep reads it.
- **Using the headline release.** It picks the earliest *upcoming* date, so a film that opened
  limited last week and goes wide next week would look unopened.
- **The UTC day** was the recommendation, for agreement with the calendar. Tom chose Eastern. The
  calendar lists a film through the whole UTC day it opens, so the two do not contradict each other.

## Implementation

**Opening lookup: new `src/upmovies/catalog/opening.py`.**

- `Opening(date, country)`, a frozen dataclass.
- `openings(session, film_ids) -> dict[UUID, Opening]`: one statement for the whole batch, films
  with no opening absent. Use `THEATRICAL_RELEASE_TYPES` and `PRIMARY_REGION` from `release_grade`,
  and skip empty origin codes as `headline_releases` does. US rows sort before origin rows, then
  earliest date, then row id.
- `opening_today() -> date`: the Eastern day. The only place the time zone is named.

**Stage: `public/arc.py`.** `derive_arc_stage(status, *, opening: date | None, today: date) -> str`
stays pure. Both new arguments are required, so a forgotten call site fails the typecheck. Rewrite
its docstring: the stage comes from TMDB data (status and dates), and news still never sets it
(NEU-452).

**Call sites.** Each looks openings up once per request or batch, never per row:

| Where | Note |
|---|---|
| `_film_index_items` (search) | takes the openings as an argument |
| `_film_row_out` (entity pages) | openings join `_FilmRowLookups` |
| `get_entity_events` | beside the countries lookup |
| `get_film_detail` | one film |
| `_feed_day_item` (both callers) | beside `countries_by_film` |
| `digest_sender.load_lines` | beside `countries`; uses `opening_today()`, not the run's UTC day |

**API.** `FilmDetailResponse` gains `opening: OpeningOut | None = None`, with `date` and
`place: str | None`. It is set only when the opens line should show, so the frontend decides
nothing. `place` is null for a US opening of a film whose origin countries include the US or are
unknown.

`place` is prose, so it needs its own names: "the US", "the UK", "the UAE", "the Netherlands", "the
Philippines", "the Czech Republic", "the Dominican Republic". Any other country uses
`country_display_name` with the stored name, falling back to the code. Put this beside it in
`public/country.py` and leave `COUNTRY_DISPLAY_NAMES` alone, since title parentheticals use it.

**Frontend.** `FilmDetail` gains an optional `opening`. `FilmHeader` renders the line above
`ArcStepper` with `formatEventDate`, and nothing when `opening` is missing or null. Either deploy
order works (UX-6): an older API sends no `opening`, and an older frontend ignores it.

**Docs.** `CONTEXT.md` gains **Opening** (written with this spec).

No migration, no new setting, no change to stored data.

## Acceptance criteria

| # | Criterion | Verified by |
|---|---|---|
| 1 | Every row of D-2 holds, with the opening yesterday, today and tomorrow | `tests/unit/public/test_arc.py` |
| 2 | D-1: limited before wide; US beats an earlier own-country date; own-country fallback; several origin countries; premiere, digital and third-country dates ignored; none | integration test of `openings` |
| 3 | `opening_today()` gives the previous day at 02:00 UTC, in winter and in summer | unit test with a fixed clock |
| 4 | A `Released` film with a US date ahead is not `released` on its page, in search, on entity pages, in either feed or in the digest; a `Post Production` film whose US date has passed is `released` there | one integration test per call site |
| 5 | A `Released` film with no opening stays `released`; with an own-country date ahead it is `wrapped` | integration test |
| 6 | `opening` is null for a canceled film, an opened film and a film with no opening; `place` follows D-4 | integration test on `/films/{ref}` |
| 7 | The header shows the line with and without a place, and no line when `opening` is null or missing | `FilmHeader.test.tsx` |
| 8 | In production no film breaks D-2 | the check below |

**Production check, right after deploy.** In a Python shell in the deployed backend container, load
every film's id and status, call `openings` in batches, and pass each through `derive_arc_stage`
with `opening_today()`. Assert that no film with an opening ahead is `released`, and that every
opened film that is not `Canceled` is. Then open these pages:

- Remain: Wrapped, "Opens Feb 5, 2027".
- Blue Hour: Wrapped, "Opens Mar 10, 2027 in France".
- The Odyssey: Released, no opens line.

If a date has moved by then, take another film from the same check. Nothing here waits for an
opening day: criteria 1 and 3 cover the flip with fixed dates. No validation ticket is needed.

## Out of scope

- In development, and what Announced means (NEU-3083).
- Refreshing status or dates for films the sweep has stopped reading.
- "Opens" on entity-page rows. They use the headline release, which counts opening day as upcoming,
  so a row can read "Opens Dec 18, 2026" on the day the film page turns Released.

## Known limits

- **A date that moves after we stop refreshing.** The sweep skips `Released` films, and the daily
  release-date poll reads only films past their US date or followed by somebody. If a held film's
  opening slips, its page turns Released on the old date. That is no worse than today, when the same
  film already reads Released.
- **Odd TMDB data.** "Untitled Immaculate Reception Film" has a past US digital date and a US
  theatrical date ahead. It reads Wrapped until the theatrical date.
