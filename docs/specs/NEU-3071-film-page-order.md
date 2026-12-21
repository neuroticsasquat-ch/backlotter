# NEU-3071 — A film page opens with the film, its date and what changed

**Ticket:** NEU-3071 · **Story:** NEU-3094 · **Project spec:** `bl-ux-audit-fixes-project-spec.md`
(UX-4 to UX-7 apply) · **Builds on:** NEU-3068 (open plot) and NEU-3064 (the opens line), both
merged · **Blocked by:** nothing · **Blocks:** NEU-3085 (flat update list) · **Related:** NEU-3070
(studio and people pages), which uses the fold built here · **ADRs:** 0029 (entity-page cache).
None changes.

Written by `/personal:planit NEU-3071` on 2026-12-16, from an interview with Tom. Where this file
and the ticket differ, this file governs.

## Problem

A visitor to a film page wants to know what the film is, when it opens and what changed. The plot
comes after the details and release dates, and the updates come last, after cast, crew and
companies.

**Evidence**, from production on 2026-12-16 at 390 × 844:

- On The Housemaid's Secret the plot starts at 910 px and Latest updates at 1,246 px. The first
  screen ends at 844 px, and the site header and search bar take its first 142 px.
- List lengths, over 119 films drawn at random from the sitemap:

| List | Median | 90th percentile | Most | Films with more than 5 |
|---|---|---|---|---|
| Updates | 1 | 4 | 9 | 7 |
| Release dates | 1 | 1 | 2 | 0 |
| Cast | 6 | 17 | 64 | 66 |
| Companies | 2 | 4 | 12 | 6 |

## The page

One layout at every width, as today.

| # | Section | State |
|---|---|---|
| 1 | Title and year, then the status line | Always shown |
| 2 | Follow, Trailer and Where to watch (TMDB), then the follow cue | Each when it applies |
| 3 | Poster, with the progress steps and the director and writers beside it | Always shown |
| 4 | Plot | Open, as NEU-3068 built it |
| 5 | Latest updates | Open, folds |
| 6 | Release dates | Open, US first, never folds |
| 7 | Cast | Open, folds |
| 8 | Crew | Closed |
| 9 | Details: country, collection, runtime, rating, genres, companies, IMDb and TMDB | Closed |

```
The Housemaid's Secret (2027)
Wrapped · Opens Dec 17, 2027
[ Follow ] [ Trailer ]
Following a film puts its news in your timeline…
+--------+  o In development
|        |  o Shooting
| poster |  @ Wrapped
|        |  . Released
|        |  Director    Paul Feig
+--------+  Screenplay  Rebecca Sonnenshine
Plot
```

## Decisions

**D-1. The status line** sits under the title: the stage, then the opens line when there is one,
joined by " · ". "Wrapped · Opens Dec 17, 2027", or "Shooting" alone.

- The stage is `arcStageLabel(film.arc_stage)`. The date and place are `film.opening`, worded as
  now. The frontend works out neither (UX-1, NEU-3064).
- "Next date" means the opening only. After a film opens, its digital date is under Release dates.
- The opens line leaves its place above the steps. The stage now shows twice, on purpose: the line
  answers the question, and the steps show how far along the film is.
- A canceled film's line reads "Canceled", and the red banner still replaces the steps.

**D-2. One row of buttons.** Follow, Trailer and Where to watch (TMDB) sit side by side and wrap.

- An open trailer player takes the full width under the row, above the follow cue.
- Where to watch keeps its rule (`watchable`, D-1542.8), link and wording, and takes the look of
  the other outline buttons.
- A control that does not apply leaves no gap. The follow cue shows only with the Follow button.

**D-3. Director and writers sit beside the poster**, under the steps or the canceled banner: the
Director, Screenplay, Writer and Story rows as today, every name linked as today. With no poster,
the block takes the full width.

**D-4. Details is one closed section.** Companies stop being a section of their own and become a
row in it, still linked to their studio pages. Crew stays a closed section of its own.

**D-5. The fold** is one rule for every page type, and NEU-3070 reuses it.

- A list folds to its first five rows, and only when that hides three or more. Seven rows show
  whole; eight show five and "Show all 8".
- The limit is a parameter, since NEU-3070 plans three for Recently released. The minimum of three
  hidden rows is not.
- The control is a real `<button>` under the rows, with `aria-expanded` and `aria-controls`. It
  opens the rest in place, then reads "Show fewer".

**D-6. Folded rows are always in the HTML.** The server renders every row and marks the folded ones
`hidden`. Search engines see every link, opening is instant, and a link to a folded update can find
it. A closed `<details>` meets the rule already.

**D-7. Latest updates** is an open section, no longer a disclosure, with its count in the heading.

- Updates run newest first within a day. The API sends them oldest first, so the page reverses each
  day's two lists. The API does not change.
- The fold counts updates, not days, in page order: newest day first, In the news before Not yet
  reported. A day or section heading whose updates are all folded is folded with them.
- The day headings, section bars and `SECTION_SPLIT_EXPLAINER` stay. NEU-3085 and NEU-3086 own them.

**D-8. A link to one update opens the fold.** Any `/film/<ref>#event-<id>` opens the list if that
update is folded, then scrolls to it. This covers a first load, a move from the feed, and a "later
retracted" link on the page itself.

- The digest links to the film page and not to single updates. That stays as it is. The ticket and
  the milestone said otherwise, and were corrected on 2026-12-16.

**D-9. A section with nothing in it does not show.** "No updates yet — check back soon." goes.
Details always has the TMDB link, so it always shows.

**Rejected**

- The opens line alone under the title: a film with no date would have nothing there.
- Director and writers inside the closed Details: two taps to learn who made the film.
- A second header layout for wide screens: the column is 768 px at most and already reads well.
- Adding folded rows on tap: search engines would lose the links.
- Folding whenever there are more than five: with a median cast of six, the button would often
  hide one name.
- Folding release dates outside the US: no sampled film has more than two dates.

## Changes

All under `frontend/src/`. No API change, no migration, no setting.

**The fold: new shared module.** A pure function from total and limit to the number of rows shown,
and a "Show all" button component. Put them outside `components/film/`, because NEU-3070 uses them.
`hidden` beats the rows' `flex` class: Tailwind 4's base styles make `[hidden]` `display: none
!important`.

**`routes/film.tsx`:** the new order. Key Latest updates and Cast on `film.ref`, as `FilmPlot` is,
so a move to another film starts folded.

**`components/film/FilmHeader.tsx`:** D-1 to D-3. The spec sheet and `ExternalLinks` leave it.
Rewrite its doc comment, which explains the old layout.

**`components/film/TrailerEmbed.tsx`:** the header needs the button in the row and the player under
it. `EventCard` keeps today's behaviour. The player is still mounted only when opened.

**New `FilmDetails.tsx`:** D-4, on `CollapsibleSection`. It takes over `ProductionCompanies.tsx`,
which goes, and `ExternalLinks`, which loses `watchable`.

**`EventTimeline.tsx`:** D-7 to D-9.

- The fold state must not be worked out from the hash during render. The server never sees the
  hash, so that would be a hydration mismatch (UX-5). Open the list in an effect, then scroll once
  the row is visible.
- React Router's `ScrollRestoration` also scrolls to a hash, but a hidden row cannot be scrolled
  to, so the component has to do it.
- Run the effect on every navigation, not only when the hash changes. Following the same link again
  after "Show fewer" must work. The marker in `EventCard.tsx` is a plain `<a href="#…">`; make it a
  `Link`, so each click is a navigation.

**`ReleaseDates.tsx`:** US rows first, otherwise the API's order.

**`FilmCredits.tsx`:** an open section with the fold, replacing the disclosure.

**Glossary (`CONTEXT.md`).** **Fold** was added with this spec. The PR updates two entries it makes
untrue (UX-4): **Title parenthetical** (the director is now listed beside the poster, not in a spec
sheet) and **Where to watch** (the link is now beside Follow, not IMDb and TMDB).

## Acceptance criteria

| # | Criterion | Verified by |
|---|---|---|
| 1 | Sections follow the table's order and states | `film.test.tsx` |
| 2 | The status line: stage with date, with date and place, alone, and Canceled with the banner | `FilmHeader.test.tsx` |
| 3 | Buttons: each shows only when it applies; the player opens under the row | `FilmHeader.test.tsx` |
| 4 | Director and writers show outside Details, linked | `FilmHeader.test.tsx` |
| 5 | Details holds every row of D-4 and is closed | `FilmDetails.test.tsx` |
| 6 | The fold: 5, 7, 8 and 9 rows, and a limit of 3; works by keyboard; reports `aria-expanded`; reads "Show fewer" when open | tests of the shared module |
| 7 | Server-rendered HTML holds every cast member and every update | a `renderToString` test, as `FilmPlot.test.tsx` does |
| 8 | Updates run newest first within a day, and a fully folded day hides its heading | `EventTimeline.test.tsx`. Its "orders events within a day newest-first" test asserts the opposite today; correct it |
| 9 | A hash for a folded update opens the list and scrolls to it, on load and on a link click, and again after "Show fewer". A hash for a visible or unknown update leaves the fold alone | `EventTimeline.test.tsx`, spying on `scrollIntoView` |
| 10 | No updates, no trailer, no cast, no crew, no dates, no plot: no empty section or gap | `film.test.tsx` |
| 11 | US dates come first | `ReleaseDates.test.tsx` |
| 12 | At 390 × 844, the title, status line, Follow and the start of the plot are on the first screen | the check below; jsdom has no layout |

**Criterion 12 was tried before this was written.** Rearranging the live pages to this layout in a
browser put the third line of the plot at 729 px on The Housemaid's Secret (with a Trailer button
added), and at 725 px on Falcon, which has five director and writer names, the most in the sample.

**Production check, right after deploy**, in a private window at 390 × 844. Each deploy starts with
an empty page cache, so nothing waits for the hour.

1. `/film/1611116-the-housemaid-s-secret`: criterion 12, and the order of the sections.
2. `/film/1541900-falcon`: criterion 12 with the most names.
3. `/film/1509671-untitled-saw-film`: nine updates, so "Show all 9". No cast section.
4. `/film/1509671-untitled-saw-film#event-e05f96a8-3539-4be4-ac30-f1bbbad20914`, the oldest of the
   nine: the list opens and the page lands on it.
5. `/film/1599230-elsinore`: "Released", Where to watch beside Follow, and the US date above the
   British one.

If a film has changed by then, pick another from the same kind. No validation ticket is needed.

## Out of scope

- The look of each update, and the day and section headings over it (NEU-3085).
- The text that explains the section split, and the follow cue (NEU-3086).
- Text and tap sizes (NEU-3088), and the site header and search bar (NEU-3079).
- Studio, franchise and people pages (NEU-3070).
- Digest links to single updates. Nobody has asked for them.

## Known limits

- With JavaScript off, "Show all" does nothing and the folded rows stay hidden. Crew and Details
  still open.
- A title of three lines or more pushes the plot down. The longest in the sample is 40 characters.
