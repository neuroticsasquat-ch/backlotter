# NEU-3085 — Updates on film, studio, franchise and people pages are one flat, dated list

**Ticket:** NEU-3085 · **Story:** NEU-3095 · **Project spec:** `bl-ux-audit-fixes-project-spec.md`
(UX-4 to UX-7 apply) · **Builds on:** NEU-3070, NEU-3071 and NEU-3082, all merged · **Blocked by:**
NEU-3084 and NEU-3086, which change the same files · **Blocks:** NEU-3088 · **ADRs:** 0016 (amended
with this spec); 0029 stands.

Written by `/personal:planit NEU-3085` on 2026-12-16, from an interview with Tom. Where this file
and the ticket differ, this file governs.

## Problem

These pages borrow the feed's layout for a handful of updates. Each update sits under a day heading,
a group heading and a note, so there is more heading than content.

Studio, franchise and people pages also give two dates for most updates: the heading is the day we
published it, and a "first seen" line gives the day it happened. The film page gives only the second,
so one update has different dates on two linked pages.

**Evidence**, from the public API on 2026-12-16: 133 film pages and 141 entity pages, drawn at random
from the sitemap with a few large studios added.

| | Film pages | Entity pages |
|---|---|---|
| Updates in the sample | 300 | 82 |
| Updates on a page that has any: median, 90th percentile, most | 2, 4, 13 | up to 23 |
| Days with one update | 194 of 242 | 44 of 52 |
| Most updates in one day | 3 | 14 (Blumhouse) |
| Published on a later day than it happened | 136 | 73, nearly all by four or five days |

The four or five days are the sweep's wait before it publishes a credit or company change.

## Decisions

**D-1. One flat list, newest first.** No day headings, no update groups, no notes under headings. The
section title ("Latest updates" or "Recent activity") and its count stay, and rows are list items with
no headings of their own.

**D-2. The date is the day the update happened** (`occurred_at`, in UTC), on all four page types, and
the list is in that order.

- Nothing else says when it was published, so "first seen" goes.
- Order within a day is by time too. A trade story no longer comes before TMDB updates of that day.
- Updates with the same time keep today's order: the later-published first.
- All updates, My feed and the digest keep the publication day. ADR-0016 is amended.

**D-3. The row:**

```
CoComelon: The Movie (India/UK/USA, Dir: Kathleen Good, 2027)      entity pages only
Universal Pictures is no longer listed as a production company.
Dec 6, 2026 · Listed on TMDB, not verified
```

```
Yeon Sang-ho will direct the film.
Aug 29, 2026 · ScreenRant ↗
```

1. The film's title with its parenthetical, linked. A film page leaves it out.
2. The sentence.
3. One small grey line: the date, then the source.

**D-4. Every row shows its date, with the year**, even when the row above has the same one.

**D-5. The source** is one of:

| The update | Source |
|---|---|
| Has a linked story | its outlets, each a link, separated by " · " |
| Has none | the **trust note** of the group its type is in: "From TMDB", or "Listed on TMDB, not verified" |
| Has a linked story, but the API sent no outlets | nothing: the line is the date alone |

The word "Sources" and the chips' outlines go. Links still open in a new tab with the story's title
as their tooltip.

**D-6. No type label on any row**, an unknown type included.

**D-7. "Unconfirmed" stays before the sentence**, on trade stories that are not `confirmed`, and
nowhere else.

**D-8. Everything else keeps its place and its rule:**

```
[UNCONFIRMED] The sentence. [EDITED] later retracted
Dec 6, 2026 · Variety ↗ ×  · Deadline ↗ ×          × for admins
Availability from JustWatch                         now_available only
[ Watch trailer ]                                   the player opens under it
Edit   Reset to AI   Remove event                   admins
```

**D-9. The fold, the count, "Load more" and links to one update do not change** (NEU-3070 D-6 to D-8,
NEU-3071 D-5 to D-8). The fold counts rows in the new order.

**D-10. The info panel's first entry reads "A linked outlet" on these pages.** NEU-3086 names it "In
the news", after a heading these pages no longer have. The text under it stays, and the feeds keep
"In the news".

**D-11. My feed does not use this row**, on a quiet day or any other.

### What is kept from the December activity tickets

| Ticket | Kept |
|---|---|
| NEU-3049: name the film | yes |
| NEU-3050: the title parenthetical | yes |
| NEU-3051: group by day, section and type | no, replaced by D-1. `news_backed`, which it added to the API, now picks the source (D-5) |

## Tried before this was written

The row was drawn over four live pages at 390 px wide, with the same text sizes as today. "Now" is
without the admin controls.

| Page | Rows shown | Now | Flat |
|---|---|---|---|
| Universal Pictures | 7 | 1,287 px | 631 px |
| Blumhouse Productions | 5 of 23 | 708 px | 490 px |
| Untitled Saw Film | 6 | 807 px | 464 px |
| The Housemaid's Secret | 3 | 593 px | 327 px |

Three outlets wrap the last line to two. Nothing scrolled sideways.

## Rejected

- **The publication day on entity pages.** The film page, one tap away, would show a date about four
  days earlier with nothing to explain it.
- **Both dates on the row.** Nearly every studio row would carry two.
- **The date after the title and the source inside the sentence** (the ticket's sketch). Titles with
  their parenthetical fill the line, so the date often wraps, and outlet links inside running text
  are hard to tap.
- **The date and source first.** The least interesting line would lead every row.
- **The date once per day.** A row without one looks like missing data, and the fold can cut a day.
- **A type label, on trade stories or on every row.** Nearly all repeat the sentence.
- **"Unconfirmed" in the source line.** The caution would come after the claim, and not match the feed.
- **Sorting by the day it happened in the API.** Paging runs on the publication time, and no sampled
  page has more than one page of updates. Sorting in the browser needs no API change.
- **A flat My feed on quiet days.** My feed is laid out by what someone follows, which a flat list
  loses, and a layout that changes with the day's count is hard to learn.

## What changes

Frontend only. No API, database, setting or digest change. Paths are under `frontend/src/`. Line up
with NEU-3084 and NEU-3086 as merged; the names here are from `main` @ c530b33.

- **One shared list component** for `EventTimeline` and `EntityActivitySection`. It takes rows in page
  order, each an event, whether it has a linked story, and optionally its film. It owns the fold, the
  hash hook, the `<ol>` and "Show all". The two callers keep what differs: the section title and
  count, the info button, paging, and the reset when the loader hands over another entity.
- **`EventCard.tsx`** becomes the row of D-3 and D-8.
  - `day`, `showBeat` and `showConfidence` go. It needs only whether the event has a linked story.
  - The element with `eventAnchorId` must still wrap the whole row, title included.
- **`SourceLinks.tsx`**: links inside the date line, with the admin `×` beside each. `EventCard` is its
  only user. The feed has its own.
- **Order**: one pure function that sorts by `occurred_at`, newest first. Use `instantKey` from
  `lib/trailers.ts`, moved somewhere shared. Comparing the strings is wrong, because the API leaves
  out a zero fraction. The sort must be stable and read no clock (UX-5).
  - Film page: join every day's `news_events` and `tmdb_events`, marking which list each came from.
    Break ties on `created_at`, newest first.
  - Entity page: sort all the loaded items. They arrive latest-published first, which settles ties.
- **Trust notes** come from `TRUST_NOTES[updateGroupOf(event_type)]`, so they cannot drift from the
  feed's.
- **The updates panel** (`UpdateSourcesInfo.tsx` in NEU-3086) takes the first entry's name.
- **Goes, if nothing else uses it by then:** `layoutEntityActivity` and `ActivityDay`,
  `groupCardsByUpdateGroup` and `CardUpdateGroup`, `UpdateGroupList`'s `hidden`, and
  `groupEventsByDay`, which is already unused. `isNewsBacked` stays.
- **Comments** that describe the old layout: the files above, `UpdateGroupList.tsx`,
  `SectionHeading.tsx`, `FilmTitleLink.tsx`, `feed-groups.ts`, and `occurred_at` and `news_backed` in
  `api/types.ts`. In the API, the docstrings of `_entity_events_page` and `get_entity_events`
  (`public/service.py`), which say how the page files and orders cards.

Written with this spec, to land in the same PR: **Update row** and the entries it touches in
`CONTEXT.md`, the amendment to ADR-0016, a note on EF-18 in `bl-entity-follows-project-spec.md`, and
the NEU-3085 row in the project spec.

**Either deploy order works (UX-6)**: the API does not change.

## Acceptance criteria

| # | Criterion | Verified by |
|---|---|---|
| 1 | A film, person, studio and franchise page show one list with no day or group heading | `EventTimeline.test.tsx`, `EntityActivity.test.tsx`, route tests |
| 2 | Rows run by `occurred_at`, newest first, across a film's two lists and an entity's loaded pages, including two times that differ only below a millisecond, and ties | tests of the sort function |
| 3 | Every row has a `<time>` with the `occurred_at` day and its year. An update published later shows no second date | row tests |
| 4 | The source follows D-5 for each group, an unknown type, and a story with no outlets | row tests |
| 5 | No row has a type label. "Unconfirmed" shows only on an unconfirmed trade story, before the sentence | row tests |
| 6 | An entity row names and links its film with the parenthetical; a film page row does not. A card with no film fields still renders | `EntityActivity.test.tsx`, `EventTimeline.test.tsx` |
| 7 | "Edited", "later retracted" (linked and not), the JustWatch credit and the trailer player still work | row tests |
| 8 | Admins can edit, reset, remove and delink; others see none of it | the existing `EventCard` admin tests |
| 9 | The fold: 7 rows whole, 8 fold to 5, every row in the server HTML, and a link to a folded update opens the list and lands on it, also after "Show fewer" | the existing fold tests, on the new order |
| 10 | Load more adds rows in date order, keeps each once, and shows only while the list is open | `EntityActivity.test.tsx` |
| 11 | The section title is the only heading in the section, an `h2` | component tests by role |
| 12 | The panel's first entry is "A linked outlet" here and "In the news" on both feeds | component tests of all four places |
| 13 | All updates and My feed render as before | their tests pass unchanged |

Tests that assert day headings, groups, notes or "first seen" on these pages assert the opposite of
this spec. Rewrite or remove them.

**Production checks, right after deploy, in one sitting.** Each Worker build has its own page cache,
so there is no hour to wait. Counts are from 2026-12-16 and will drift.

1. `/studio/33-universal-pictures` at 390 × 844: one list, no day headings. The CoComelon row says
   Dec 6, 2026. Open its film: the same update has the same date there.
2. `/film/1611116-the-housemaid-s-secret`: the casting rows name their outlets, and the links open the
   stories. "Shooting has wrapped." says "From TMDB".
3. `/film/1509671-untitled-saw-film#event-<id>`, with the id of its oldest update from
   `https://api.backlotter.com/films/1509671-untitled-saw-film`, and the same for
   `/studio/3172-blumhouse-productions`: the page lands on that row, and Blumhouse's list opens.
4. `/person/1397778-anya-taylor-joy`, or any person with activity, and a franchise with activity: the
   same list.
5. Signed in as an admin, on a film page with outlets: Edit opens with the update's text, Remove event
   asks first, and each outlet has its `×`. Cancel both. Don't press `×`, which acts at once. Saving
   is covered by the `EventCard` tests.
6. The browser console shows no hydration warning on any of them.
7. `/feed` still has its day and group headings.

Nothing here waits for a scheduled run or for new data, so there is no validation ticket.

## Out of scope

- Where the list sits, its title, and how many rows show before "Show all".
- All updates, My feed and the digest.
- Text and tap sizes (NEU-3088). **For that ticket:** the outlet links are now plain text links on the
  row's last line, about 16 px tall. They are separate from the film link.
- Wording of update text. Old updates keep their old sentences.

## Known limits

- **A studio page and My feed date the same update differently**, usually by four days. Film pages and
  the feed already do (ADR-0016).
- **"Load more" can place a row above ones already on screen**, because pages arrive by publication
  day. It needs more than 100 updates on one page, and the largest found has 23.
- **An unknown type reads "Listed on TMDB, not verified"**, as Other updates does on the feed.
