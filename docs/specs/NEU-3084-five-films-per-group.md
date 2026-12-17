# NEU-3084 — Five films per group, then Show all

**Ticket:** NEU-3084 · **Story:** NEU-3093 · **Project spec:** `bl-ux-audit-fixes-project-spec.md`
(UX-4 to UX-7 apply) · **Builds on:** NEU-3069 (film order), NEU-3082 (update groups), and
NEU-3070 and NEU-3071 (the fold), all merged · **Blocked by:** nothing · **Blocks:** NEU-3088,
NEU-3089 · **ADRs:** none changes.

Written by `/personal:planit NEU-3084` on 2026-12-16, from an interview with Tom. Where this file
and the ticket differ, this file governs. They differ on two points: the button's wording and when
it appears (D-1), and what "three screens" covers (D-2).

## Problem

All updates lists every film in full, so a few trade stories are followed by several screens of
small changes.

**Evidence.** Production on 2026-12-16, after NEU-3069 and NEU-3082, at 390 × 844, over the newest
30 days with updates (17 November to 16 December). The limits were applied to the live page in the
browser, with a stand-in for the button:

| Phone screens per day | Median | Longest | 16 Dec |
|---|---|---|---|
| Today | 3.9 | 11.0 (1 Dec) | 5.7 |
| **Five films per group** | **1.9** | **3.1** (9 Dec) | **2.2** |
| Three films per group | 1.6 | 2.7 (9 Dec) | 1.9 |
| In the news alone | 0.5 | 1.8 (9 Dec) | 0.8 |

- 50 of the 54 groups other than In the news have eight films or more. The other four have five or
  fewer, and none has six or seven.
- 870 of their 1,131 film rows would be folded.

The ticket's 7.1 screens for 16 December was measured before the other M2 tickets shipped.

## Decisions

**D-1. All updates uses the shipped fold** (NEU-3071 D-5), one list per group per day.

- A group shows its first five films and folds only when that hides three or more. Seven films show
  whole. Eight show five and "Show all 8", which opens the rest in place and then reads "Show
  fewer".
- The first five are the first five in film order. The fold never picks its own.
- It applies to every group except **In the news, which never folds**.
- Each group opens on its own. "View more" adds days and leaves open groups open.
- Headings stay bare. The count is on the button only.

**D-2. The limit is five, and a heavy news day may pass three screens.** The target is that
16 December measures three screens or less, and that any day over three is over because of In the
news. 28 of the 30 days are within it. The other two are 9 December (3.11 screens, 13 films In the
news) and 11 December (3.05, 11 films).

**D-3. A film's changes stay one per line in its row**, as NEU-3082 ships them. 126 of the 1,131
rows hold more than one. JustWatch is credited once, at the foot of the row (NEU-3082 D-8). Nothing
changes here, so the ticket's "joined in its one row" is already met.

**D-4. My feed and the digest do not fold.** They hold only what the reader follows. In the one My
feed measured, the largest group in 30 days had three films. The signed-out home page is All
updates, so it folds.

**D-5. Folded rows stay in the HTML, marked `hidden`** (NEU-3071 D-6). On `/feed` that day they were
115 rows: about half the page's elements, but 7.5 KB of 51 KB compressed.

**D-6. The poster strip uses only films that show while folded**, in reading order, still at most
eight. It does not change when a group opens. My feed's strip and the digest's do not change.

**D-7. "Show fewer" keeps the button in view and focused.** The button sits under the rows, so
closing a list of 59 films removes several screens above it. Browsers that don't correct for that
would leave the reader days further down. The fix goes in the shared fold, so film, studio,
franchise and people pages get it too.

**D-8. Each button says which list it opens, to screen readers.** Three days can show six buttons
that differ only by number. The button takes optional hidden text after its visible words, such as
"Show all 32" followed by "Film updates, Wednesday, December 16, 2026". Other pages are unchanged.

**A link to an update behind the button** needs nothing. No link points at a row on All updates:
its rows have no anchors, "later retracted" goes to the film page, and the digest links to films.

## Rejected

- **"Show 29 more", on any group above five** (from the ticket). It would be a second rule and a
  second wording beside the shipped one. In 30 days the two rules fold exactly the same groups.
- **Three films per group.** Every measured day would be under three screens, but two more films per
  group would go behind the button on every ordinary day to fix two heavy news days.
- **Limiting In the news.** M2's shared contract rules it out.
- **Running a film's changes together in one paragraph.** It saves 0.01 of a screen on the median
  day, and puts retraction links and edited marks mid-sentence.
- **Folding My feed, or cutting the digest to five with a link.** Either could hide something the
  reader asked to be told about.
- **Adding the rows on tap.** Search engines would lose the links, and the data is in the page for
  hydration anyway.
- **A strip over all the day's films.** On 19 of the 30 days at least one of its eight posters would
  be for a folded film, and on 14 December five would. Leaving them out still fills the strip: it
  drops to seven posters on two days and never lower because of the fold.

## What changes

Frontend only. No API, database or digest change.

- **`lib/feed-groups.ts`.** A film group's layout carries how many rows it shows while folded.
  `layoutFeedDay` sets it with `foldShown`, and to every row for In the news. `layoutTimelineDay`
  sets every row. `dayPosterLeads` walks only those rows. The renderer reads the same number, so the
  strip and the rows cannot disagree. `useFold(total, shown)` gives back `shown` for any value set
  this way.
- **`components/feed/FeedDayGroups.tsx`.** One component per group holds its `useFold` and draws the
  rows and the `ShowAllButton`. It sits under the day's and the group's keys, so its state survives
  "View more".
  - The rows need an element of their own for `aria-controls`. Today they are siblings of the
    heading and the note. The row stripe counts siblings (`odd:`), so add the same wrapper on My
    feed, and the two keep the same stripe.
  - `FilmGroupRows` is shared with `TimelineDayGroups.tsx`, which passes no fold.
- **`components/fold/`.** D-7 and D-8, in the shared hook and button. The scroll must do nothing
  when the button is already in view, so it does not fight a browser that corrects by itself.
- **Server and first client render agree** (UX-5): `useFold` starts closed on both, and the poster
  strip never reads the open state.
- **Docblocks.** `UpdateGroupList.tsx` (why the heading has no count), `FeedDayPosters.tsx`,
  `filmsInReadingOrder`, `dayPosterLeads`, `lib/fold.ts` and `ShowAllButton.tsx`.

Written with this spec, to land in the same PR: **Fold** and **Poster strip** in `CONTEXT.md`, NR-6
marked fully superseded in `bl-not-yet-reported-by-type-project-spec.md`, and the NEU-3084 row in
the project spec.

## Acceptance criteria

| # | Criterion | Verified by |
|---|---|---|
| 1 | Groups of 5 and 7 films show whole with no button. A group of 8 shows five and "Show all 8" | `FeedDayGroups` tests |
| 2 | In the news with 13 films shows all 13 and no button | the same |
| 3 | The button opens its own group only, by click and by keyboard, reports `aria-expanded`, and reads "Show fewer" when open | the same |
| 4 | The five shown are the first five the API sent, and the rest are in the server-rendered HTML, marked `hidden` | the same, with a server render |
| 5 | An open group stays open after "View more" | `GlobalFeed.test.tsx` |
| 6 | A film with two changes in one group has one row with both lines, folded or not | `FeedDayGroups` tests |
| 7 | The strip skips folded films, goes on to the next group, and does not change when a group opens | `feed-groups.test.ts`, `FeedDayPosters.test.tsx` |
| 8 | A My feed group of 8 films shows all 8, with no button, and all of them feed its strip | `TimelineDayGroups.test.tsx` |
| 9 | After "Show fewer" the button is scrolled into view and has focus | test of the shared fold, spying on `scrollIntoView` |
| 10 | Each button's accessible name starts with its visible text and names its group and day | `ShowAllButton.test.tsx`, `FeedDayGroups` tests |
| 11 | NR-6 is marked fully superseded | the diff |

**In the PR:** the length of 16 December at 390 × 844, before (5.7 screens) and after (2.2), from
the table above.

**Production checks, right after deploy, in one sitting:**

1. At 390 × 844 on `/feed`, choose "View more" until 16 December shows, and measure that day's
   section. It is three screens or less. Do the same for 1 December, the longest day today (11.0).
2. On the newest day with a folded group, the number on the button equals that group's film rows in
   `https://api.backlotter.com/feed/grouped?limit=1`. Open it by tap, then by keyboard.
3. Open the longest group on the page, go to its end and choose "Show fewer". The button is still on
   screen, in Chrome and in Safari.
4. The browser console shows no hydration warning on `/feed`, or on `/` signed out.
5. On a film page with a folded list, "Show all" and "Show fewer" still work.

Nothing here waits for a scheduled run, so there is no validation ticket.

## Out of scope

- Which films come first (NEU-3069) and what the groups are (NEU-3082).
- Text and tap sizes (NEU-3088). **For that ticket:** larger text lengthens every day, so measure
  again against D-2. The limit is one constant, `FOLD_LIMIT`, shared with the other pages.
- The US filter (NEU-3089), judged once this has shipped.
- The line about following an actor (NEU-3087). **For that ticket:** it goes below the button.

## Known limits

- With JavaScript off, "Show all" does nothing and the folded rows stay hidden, as on the other
  pages.
- Find-in-page does not reach folded rows until their group is open.
- Popularity changes daily, so which five films show on a past day can change (NEU-3069 D-2).
