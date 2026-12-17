# NEU-3088 — Update text and links large enough to read and tap

**Ticket:** NEU-3088 · **Story:** NEU-3096 · **Project spec:** `bl-ux-audit-fixes-project-spec.md`
(UX-5 and UX-7 apply) · **Builds on:** NEU-3079, NEU-3084, NEU-3085 and NEU-3086, all merged ·
**Blocked by:** nothing · **Blocks:** nothing · **ADRs:** none changes.

Written by `/personal:planit NEU-3088` on 2026-12-16, from an interview with Tom. Where this file
and the ticket differ, this file governs. They differ on three points: wide screens get the larger
text too (D-2), what "three screens" covers (D-3), and Follows and the footer are included (D-8).

## Problem

On a phone, the feeds' update text is 12 pixels and its labels 10, and most links are hard to tap
without hitting the one beside them.

**Evidence.** Production on 2026-12-16, after NEU-3084 and NEU-3085, at 390 × 844.

- `/feed` with 30 days loaded: 452 of 897 visible links and buttons in the main area are under 24
  pixels tall, and 677 are under 44.
- Film, studio and people pages already set update text at 15 pixels. Their outlet links are 20
  tall, film titles and names 17 to 20, and the Follow button 36.
- `/calendar` has nothing under 24 in its main area.

The sizes below were tried on the live page by adding CSS in the browser:

| `/feed`, 30 days, screens per day | Median | Longest | 16 Dec | Days over 3 |
|---|---|---|---|---|
| Phone, today | 1.91 | 3.11 | 2.23 | 2 |
| **Phone, 15 px** | **2.30** | **3.74** | **2.57** | **6** |
| Phone, 16 px | 2.36 | 3.99 | 2.71 | 8 |
| Wide (1280), today | 1.59 | 2.52 | 1.80 | 0 |
| **Wide (1280), 15 px** | **1.79** | **2.88** | **1.99** | **0** |

My feed, for one reader: the median day goes from 0.43 to 0.46 screens and the longest from 1.06 to
1.17. Nothing scrolled sideways on either feed.

## Decisions

**D-1. Two sizes.**

| What | Size | Line height |
|---|---|---|
| **Update text**: the sentence, and the title or name that heads a row | 15 px | 1.5 for sentences, 24 px for titles |
| **Labels**: beat, "unconfirmed" and "edited" badges, "later retracted", outlet names, dates, trust notes, the JustWatch credit | 12 px | as now |

Day, group and section headings, page titles, and the cast, crew and details lists (14 px) do not
change size.

**D-2. The same text at every width.** No breakpoints for type. The feeds then match the film and
studio pages on wide screens too.

**D-3. The fold stays at five films, and a heavy news day may pass three screens.** As in NEU-3084
D-2, the target is that 16 December measures three screens or less. Six of the 30 days are over.
Their In the news groups, which never fold, take 1.5 to 2.2 screens each.

**D-4. A film row on either feed is one large link to the film.** The title stays the only link
element. Its tap area stretches over the whole row, and the outlet links and "later retracted" sit
above it as targets of their own. It adds no height, and a screen reader still hears only the title.

- **My feed's person, studio and franchise rows do not stretch.** One row names several films. The
  name that heads the row is a link at least 24 pixels tall, and each film stays a link in its line.

**D-5. A film in an entity page's lists is one link too**: Upcoming, Recently released and No
release date yet. Poster, title, date and credits all open the film, through the title's link. The
second, hidden link on the poster goes.

- **Recent activity rows do not stretch.** They also hold outlets, a trailer player and admin
  buttons. Their title link is at least 24 pixels tall.

**D-6. Every link and button on these pages is at least 24 pixels tall**, at every width. A link
inside a sentence is exempt, as WCAG 2.5.8 allows: "later retracted", "Follow an actor", a film
named in a My feed line, and the links in the footer's two paragraphs.

- **Feed outlet links keep their outline** at 24 pixels, with 4 more pixels of tap area above and
  below. A near miss would now open the film. When they wrap, the lines are 8 pixels apart, so the
  areas do not overlap.
- Admin controls on these pages (Edit, Reset to AI, Remove event, the `×`) are at least 24 by 24.

**D-7. The main targets are 44 pixels tall below 768 pixels wide, and keep today's size above it.**
They are drawn at that height, not given a hidden tap area:

- Follow, in all its states, Trailer, Watch trailer, and Where to watch
- Show all and Show fewer, and the plot's More and Less
- View more and Load more
- the header's menu button (44 by 44) and every row in its menu

Film rows are already taller: the shortest measured 62 pixels.

**D-8. Also covered: the footer's Terms and Privacy, and the Follows page**, whose names are 17
pixels tall and whose type label is 10-pixel text.

## Rejected

- **16 pixels.** It makes 8 days of 30 pass three screens, and film and studio pages would have to
  grow as well.
- **Titles at 14.** Saves 0.02 of a screen on the median day, and puts titles below their sentences
  in size.
- **Larger text on phones only, or 14 pixels on wide screens.** Every size would need two values, and
  14 saves 0.03 of a screen over 15.
- **Folding to four films or three.** Two days would still pass three screens, and every ordinary day
  would hide more.
- **One link around the title and the sentence.** The whole sentence becomes the link's name, and
  "later retracted" cannot sit inside it.
- **Padding the title link to 44.** It adds height to every row, and the sentence still does nothing.
- **Main buttons at 44 on wide screens, or 36 with a hidden tap area.** The first makes the wide film
  header heavy. The second still looks small on a phone.

## What changes

Frontend only. No API, database or digest change. Paths are under `frontend/src/`.

- **`styles/globals.css`**: one theme size, `--text-update` (`0.9375rem`, with its line height), giving
  the class `text-update`. Labels use the existing `text-xs`. In rem, unlike today's `text-[15px]`, it
  follows the reader's browser font size.
  - **Trap:** `cn()` uses `tailwind-merge`, which takes an unknown `text-update` for a colour and
    drops it beside `text-foreground`. Register it with `extendTailwindMerge` in `lib/utils.ts`.
- **One shared badge** for the two `PILL` constants, in `FeedDayCard.tsx` (10 px) and `EventCard.tsx`
  (11 px), which differ only in size, and for the fallback beat badges that repeat them.
- **`components/feed/FeedDayCard.tsx`**
  - The film row's container becomes `relative`, and `FeedRowTitle`'s link gets an `::after` that
    covers it. Outlets and the retraction link are `relative` with a `z-index` above it.
  - `FEED_ROW` is shared with `EntityRow`, which must not stretch (D-4). Only `FeedRowTitle`
    stretches, so `relative` alone does no harm there.
  - The extra tap area on an outlet is an `::after` too. It is placed from inside the 1-pixel border,
    so it needs 5 pixels, not 4.
- **`components/feed/EntityRow.tsx`, `TimelinePage.tsx`**: the heading name, and the "All updates"
  link beside My feed's title.
- **`components/entity/FilmTitleLink.tsx`**: `text-update`, at least 24 tall, and an option to
  stretch. `EntityFilmRow` uses it, and its poster becomes a plain image. `EventCard` does not.
  Stretched rows get the feeds' hover background.
- **`components/film/`**
  - `EventCard.tsx` and `SourceLinks.tsx`: `text-update`, outlets and admin controls at 24.
  - `FilmCredits.tsx`, `FilmCrew.tsx`, `FilmHeader.tsx` (director and writers), `FilmDetails.tsx` and
    `ExternalLinks.tsx`: links at 24. Cast and crew rows trade their padding for it, so those lists
    get no longer.
  - `FilmPlot.tsx` and `TrailerEmbed.tsx`: D-7.
- **`components/ui/button.tsx`**: a new size that is 44 below `md` and today's `sm` above. Do not
  change `sm`: the admin pages use it. Used by `FollowButton`, `PersonFollowControl`, both toggles in
  `follow/access.tsx`, `TrailerButton` and the Where to watch link.
- **`components/fold/ShowAllButton.tsx`**, `ViewMoreButton` in `FeedDayGroups.tsx`, and "Load more" in
  `EntityActivity.tsx`: D-7.
- **`components/layout/`**: `MobileMenu.tsx` (button and nav rows), the stacked rows in
  `HeaderAccount.tsx`, and the legal links in `GlobalFooter.tsx`. The header must not get taller.
- **`pages/MyFollows.tsx`**: names at 24, the type label at 12.
- **Docblocks** that describe the old row: `FeedDayCard.tsx`, `EntityFilmRow.tsx`, `FilmTitleLink.tsx`.

The server and first client render agree (UX-5): everything here is CSS or static markup.

Written with this spec, to land in the same PR: the NEU-3088 row in the project spec.

## Acceptance criteria

| # | Criterion | Verified by |
|---|---|---|
| 1 | A feed film row has exactly one link to the film, named by the title and its parenthetical. Outlet and retraction links are not inside it | `FeedDayCard.test.tsx`, `FeedDayGroups.test.tsx` |
| 2 | A My feed entity row's links keep their own targets, and its heading link does not stretch | `TimelineDayGroups.test.tsx` |
| 3 | A film in an entity page's lists has one link, and its poster is not a link | `EntityFilmRow.test.tsx` |
| 4 | `cn("text-update", "text-foreground")` keeps both classes | a unit test of `cn` |
| 5 | No one-off sizes are left: `grep -rnE 'text-\[[0-9]+px\]' frontend/src/components/{feed,film,entity} frontend/src/pages/MyFollows.tsx` finds nothing | the command, in the PR |
| 6 | At 390 × 844, on `/feed`, My feed, a film, a studio and a person page and Follows: update text computes to at least 15 px and labels to at least 12, and every visible link and button is at least 24 tall, or is inside a sentence | measured in a browser before the PR, with the numbers in it |
| 7 | At the same size, every target in D-7 is at least 44 tall. At 1280 wide they measure as today | the same |
| 8 | Tapping a film row's sentence or its empty edge opens the film. Tapping an outlet, or 3 pixels above or below it, opens the story | the same |
| 9 | No page in criterion 6 scrolls sideways at 390 | the same |
| 10 | 16 December on `/feed` is three screens or less at 390 × 844. The PR gives the figure before (2.23) and after (about 2.57) | the same |
| 11 | Lighthouse's mobile accessibility score is 100 on `/feed`, and does not fall on `/calendar` | run before the PR and compare with production |

jsdom has no layout, so criteria 6 to 10 cannot be unit tests. A same-origin `<iframe>` 390 pixels wide,
added to the page from the console, gives the true phone layout in desktop Chrome.

**Production checks, right after deploy, in one sitting**, at 390 × 844:

1. On `/feed`, tap a film row's sentence: the film opens. Go back and tap an outlet: the story opens
   in a new tab.
2. Choose "View more" until 16 December shows, and measure that day's section. It is three screens or
   less.
3. On a studio page, tap a poster under Upcoming: the film opens. Open the header menu: its rows are 44
   tall.
4. On a film page with outlets, tap one: the story opens. Follow is 44 tall, and 36 at 1280 wide.
5. Run Lighthouse's mobile accessibility check on `/feed`. The score is 100.
6. The browser console shows no hydration warning on any of them.

Nothing here waits for a scheduled run or for new data, so there is no validation ticket.

## Out of scope

- The admin pages, and Settings, Import, onboarding and the account forms.
- The calendar, which already passes.
- The digest's text sizes.
- Layout: what is in a row, the order of rows, and the header's height and "production log" line.

## Known limits

- **Text in a film row is hard to select with a mouse**, because the link covers it. Tom accepted this.
- **Figures drift.** 16 December can still gain updates, and popularity changes which five films show.
