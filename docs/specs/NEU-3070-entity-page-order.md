# NEU-3070 — Studio, franchise and people pages open with what is new

**Ticket:** NEU-3070 · **Story:** NEU-3095 · **Project spec:** `bl-ux-audit-fixes-project-spec.md`
(UX-4 to UX-7 apply) · **Builds on:** NEU-3071 (the fold), merged · **Blocked by:** nothing ·
**Blocks:** NEU-3085 (flat update list) · **Amends:** EF-17 and EF-18 of
`bl-entity-follows-project-spec.md` · **ADRs:** 0029 (entity-page cache). None changes.

Written by `/personal:planit NEU-3070` on 2026-12-16, from an interview with Tom. Where this file
and the ticket differ, this file governs.

## Problem

These pages list every upcoming film, then recent releases, then recent activity. The activity is
the short part and the reason to come back, and it is the hardest to reach.

**Evidence**, from production on 2026-12-16 and 17:

- At 390 × 844, Universal Pictures' activity starts at 9,564 px, about 11 screens down.
- Most upcoming films have no date: 78 of Universal's 90, 74 of Paramount's 91.
- Of 180 pages drawn at random from the sitemap (60 of each type), 85 hold only films with no
  date, and 79 of those hold just one.
- **Some films are under the wrong heading**, on 8 of 24 well-known pages. The API splits the lists
  by TMDB's earliest date in any country, but a row shows the US date when there is one.
  Paramount's "Recently released" has a film that opens on Jan 15, 2027. Columbia's "Upcoming"
  starts with one that opened on Dec 11.

## The page

One layout for all three page types, at every width.

| # | Section | Films in it | Order | Shown while folded |
|---|---|---|---|---|
| 1 | Name, image, Follow | | | |
| 2 | Recent activity | | Newest first | 5 |
| 3 | Upcoming | The date shown is today or later | Soonest first | 5 |
| 4 | Recently released | The date shown has passed | Newest first | 3 |
| 5 | No release date yet | No date | Furthest along first | 5 |

```
[logo]  Universal Pictures
        Studio
        [ Follow ]

Recent activity (7)
...
Upcoming (12)
[poster]  The Comeback King (USA, Dir: ..., 2027)
          Opens Feb 5, 2027 · Wide · US
...
Show all 12

Recently released (4)
...
No release date yet (78)
[poster]  Film A (USA, Dir: Jane Doe)
          Wrapped
[poster]  Film B (USA)
          Shooting
...
Show all 78
```

## Decisions

**D-1. Every list is open and folds by the shipped rule** (NEU-3071 D-5): it folds only when that
hides three or more rows. So Recently released folds from six films, and the others from eight.
"No release date yet" is open too, not closed as the ticket says. It comes last, so its five rows
push nothing down, and closing it would leave 47% of pages with no film in sight.

**D-2. The heading is "No release date yet", and each of its rows gives the film's stage** where
the date would be. The ticket's "In development" is a film stage since NEU-3083, and some of these
films are Shooting or Wrapped (7 of Universal's 78).

**D-3. Films with no date run Wrapped, Shooting, In development**, then by title. The five shown
are the likeliest to get a date next.

**D-4. A film is filed by the one date its row shows**, its headline release.

- Today or later is Upcoming. Earlier is Recently released. An unconfirmed date counts like any
  other.
- A film with no date whose stage is Released is Recently released, last in the list. Its line
  reads "Released".
- Which films are on the page does not change, only which list each is in.

**D-5. The dated section stays "Upcoming"**, not "Coming soon". Warner Bros.' list runs to 2029.

**D-6. Activity is fetched 100 at a time**, the API's maximum, so "Show all 23" opens everything in
place. Blumhouse, with 23, was the only page of about 200 with more than 20.

- The heading gains a count, as on film pages.
- Past 100 the total is unknown, so the heading has no count and the button reads "Show all" with
  no number. "Load more" then shows under the rows, only while the list is open.

**D-7. The fold counts updates, not days**, in page order: newest day first, In the news before Not
yet reported, then update type by update type. A day, section or type heading whose updates are all
folded is folded with them. The headings and the explainer stay: NEU-3082, NEU-3085 and NEU-3086
own them.

**D-8. A link to one update (`#event-<id>`) opens the fold and lands on it**, exactly as on a film
page (NEU-3071 D-8): on a first load, on a navigation, and again after "Show fewer".

**D-9. An empty section does not show.** A page with no films and no activity shows one line instead:
"No upcoming or recent films. Follow to hear when one is added."

**D-10. Film rows stay as they are**: poster, title with its parenthetical, date, and a person's
credits.

**D-11. The search description counts what it describes.** Today it says "90 upcoming films … with
release dates", and 78 of those have none.

| Page has | Description |
|---|---|
| Dated films | Today's sentence, counting only the dated ones |
| Only undated films | "3 films in the works from Blumhouse, with no release dates yet." A person's reads "for" in place of "from" |
| Neither | Today's fallback |

**Rejected**

- Closing the undated list only when other sections show: a second rule, for a section that is last.
- The calendar's rows: they need stars and genres from the API, and undated films often have
  neither.
- Compact rows without posters for undated films: a third row style to maintain.
- A third list in the API: the Worker and API deploy separately, and an older Worker would drop
  every undated film until it caught up.
- Keeping pages of 20 with "Load more": Blumhouse would need two taps, and "all" would be untrue.
- Tabs for Activity and Films (from the ticket): they hide half the page.

## Changes

No migration, no setting, no change to the response shapes. One PR.

### Backend (`src/upmovies/public/service.py`)

`get_person_detail` and `_entity_film_lists` each split and sort the films. Move the split into one
shared function, so the pages cannot disagree.

- **The split (D-4)** reads the built row: `headline_release.date >= today` is `upcoming`. With no
  headline release, `recent` when `arc_stage` is `released`, else `upcoming`. Use the same UTC
  `today` that `headline_releases` is given.
- **The WHERE stays** `or_(in_play, window)`. `in_play` stops being a selected column.
  `in_play_clause` and `alert_window_clause` do not change; other jobs read them.
- **The order (D-3)**: `_film_row_order_key` ranks an undated row by stage before title. Undated
  rows still sort after dated ones in both lists, which is what lets the page split `upcoming`.
- Correct the docstrings that say `upcoming` is the in-play set: these two functions, and
  `PersonDetailResponse`, `CompanyDetailResponse` in `dto.py`, and their twins in
  `frontend/src/api/types.ts`.

`ENTITY_EVENTS_PAGE_SIZE` stays 20 in the backend. It is only the default.

### Frontend (under `frontend/src/`)

- **One shared body for all three pages.** `EntityPage.tsx` and `routes/person.tsx` draw the same
  sections with different film rows. Put sections 2 to 5 and the empty line in one component, and
  let each page pass its row. It splits `upcoming` on a null `headline_release`.
- **Key it on the entity's ref**, so a move from one entity to another starts every list folded.
- **`EntityFilmSection`**: uses `useFold` and `ShowAllButton`, takes a limit, and renders nothing
  when empty. The `empty` prop goes. Folded rows stay in the HTML, marked `hidden`.
- **`EntityFilmRow`**: with no headline release the line is `arcStageLabel(film.arc_stage)`, or "No
  date yet" when an older API sent no stage. `formatHeadlineRelease` does not change.
- **`EntityActivity.tsx`**: D-6 to D-8. `ACTIVITY_EMPTY` goes. Number the cards after
  `layoutEntityActivity`, so the numbers follow the page. `SectionWrapper` and `UpdateTypeGroups`
  need a way to be `hidden`; the feeds pass nothing and do not change.
- **`api/public.ts`**: `ENTITY_EVENTS_PAGE_SIZE` becomes 100, and its comment stops calling it the
  backend's default.
- **The hash link (D-8)**: move the two effects in `EventTimeline.tsx` into a hook beside
  `use-fold.ts`, and use it in both places. Keep its comments: the fold must not be worked out from
  the hash during render (UX-5).
- **`ShowAllButton`**: `total` becomes optional, for D-6.
- **`lib/entity-page.ts`** and `meta` in `routes/person.tsx`: D-11.

### Docs

- Done with this spec: the glossary's **Upcoming, Recently released, No release date yet**, notes on
  EF-17 and EF-18, and this ticket's row in the project spec.
- In the PR (UX-4): **Title parenthetical** names the Upcoming and Recently released rows, and should
  say every film row. Check **In play** and **Alert window** against D-4.

## Acceptance criteria

| # | Criterion | Verified by |
|---|---|---|
| 1 | Sections follow the table's order on all three page types | `studio`, `franchise` and `person` route tests |
| 2 | A film open abroad with a US date ahead is in `upcoming`; one whose US date has passed is in `recent`, though its primary date is ahead; an undated Released film is in `recent` | `test_public_entity_pages.py` over every kind, and `test_public_person.py` |
| 3 | Undated films run Wrapped, Shooting, In development, then by title, after the dated ones | the same two files |
| 4 | Undated films appear only under "No release date yet", with the right count and their stage | route tests, `EntityFilmRow.test.tsx` |
| 5 | Lists fold at their limits: 7 and 8 rows for a limit of five, 5 and 6 for three | section tests |
| 6 | The server-rendered HTML holds every film link and every loaded update | a `renderToString` test |
| 7 | A heading over updates that are all folded is hidden | `EntityActivity.test.tsx` |
| 8 | With a next cursor: no count, "Show all", and Load more only while open | `EntityActivity.test.tsx` |
| 9 | A hash for a folded update opens the list and scrolls to it, on load, on a link click, and after "Show fewer" | `EntityActivity.test.tsx`; `EventTimeline.test.tsx` still passes unchanged |
| 10 | Empty sections do not show, and an empty page shows its one line | route tests. The "says so rather than hiding" tests assert the opposite today; correct them |
| 11 | Moving to another entity starts folded | a route test |
| 12 | The three descriptions of D-11, with 1 and several films | `meta` tests |
| 13 | Every "Show all" works by keyboard and reports `aria-expanded` | `ShowAllButton.test.tsx`, which covers it already |
| 14 | At 390 × 844, activity starts on Universal's first screen | the check below; jsdom has no layout |

**Criterion 14 was tried before this was written.** Moving the section up on the live page at 390 px
wide put its heading at 318 px and its first two updates at 567 and 778 px.

**Production check, right after both deploys.** A page cached between the Worker's deploy and the
API's can hold the old lists for an hour. Don't wait for it: request the page with a
`timeline_hint=1` cookie, which bypasses the cache (`X-Backlotter-Cache: BYPASS`). Counts are from
2026-12-17 and will drift.

| Page | Expect |
|---|---|
| `/studio/33-universal-pictures`, at 390 × 844 | Criterion 14. Upcoming 12, Recently released 4 (not folded), No release date yet 78 |
| `/studio/4-paramount-pictures` | Children of Blood and Bone under Upcoming while its date is ahead |
| `/studio/5-columbia-pictures` | We're So Bad under Recently released |
| `/studio/3172-blumhouse-productions` | "Show all 23", no Load more, no Upcoming section |
| `/studio/3172-blumhouse-productions#event-43bd5053-2e32-4b42-a9d0-72f1508e83d8` | Its oldest update: the list opens and the page lands on it |
| `/person/1397778-anya-taylor-joy` | No "Show all" anywhere, and no empty section |
| `/franchise/328-jurassic-park-collection` | One film under No release date yet, and nothing else |
| `/franchise/10-star-wars-collection` | The one line of D-9 |

No validation ticket is needed: nothing here waits on a schedule.

## Out of scope

- The look of each update, and the headings over it (NEU-3085, NEU-3082).
- The text that explains the section split (NEU-3086).
- Heading, text and tap sizes (NEU-3088). These pages keep their smaller section headings.
- Which films a page reaches. The alert window does not change.

## Known limits

- With JavaScript off, "Show all" does nothing and the folded rows stay hidden, as on film pages.
- A link to an update past the first 100 does nothing: the page has not loaded it.
- A film with no country, director or year shows its stage twice, in its title and on its line.
- A film that premiered at a festival and has no other date is Recently released, marked
  "(unconfirmed)", as today.
