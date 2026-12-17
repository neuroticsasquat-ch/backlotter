# NEU-3086 — Info buttons, and a shorter sentence under Follow

**Ticket:** NEU-3086 · **Story:** NEU-3092 · **Project spec:** `bl-ux-audit-fixes-project-spec.md`
(UX-4 to UX-7 apply) · **Builds on:** NEU-3082, merged · **Blocked by:** nothing ·
**ADRs:** 0024 and 0026 (both amended with this spec); 0029 stands.

Written by `/personal:planit NEU-3086` on 2026-12-16, from an interview with Tom. Where this file
and the ticket differ, this file governs. They differ on where the button goes (D-2) and on the
sentence under Follow (D-6).

## Problem

NEU-3082 removed the printed explanation of the groups. Nothing now tells a reader what "not
verified" means, or why an update under "From TMDB" has no outlet.

The film page also prints two lines of help to everyone, every time: the caption under Release
dates, and the sentence under Follow. People who already follow films pass that sentence on every
film page.

**Evidence.** `TRUST_NOTES` in `components/film/labels.ts` is the only text about trust on any page.
`ReleaseDates.tsx` and `FilmHeader.tsx` print their lines with no condition.

## Decisions

**D-1. One shared info button.** A small "i" that opens a short panel.

- It opens by tap, click, Enter and Space, and never by hover.
- It closes with Escape, a tap outside, or a second press. Escape returns focus to the button.
- Its name says what it explains: "About where updates come from", "About which dates we show".
- Its own box is at least 44 by 44 pixels. The icon is smaller, and the line it sits on does not
  get taller.
- The panel stays at least 16 pixels from each side of the screen, and scrolls if it is taller than
  the space it has.

**D-2. The updates panel has one button per page**, not one per group heading:

| Page | Beside |
|---|---|
| All updates (`/feed`, and `/` without access) | the page title |
| My feed, its loading and empty states included | the page title |
| Film | Latest updates |
| Person, studio, franchise | Recent activity |

On the film and entity pages it comes after the count, and is absent when the section is.

**D-3. The updates panel explains by source**, in the words readers see under the headings. The text
is the same on every page:

> **Where updates come from**
>
> **In the news**
> A trade outlet reported it, and the update links to the story. "Unconfirmed" marks a report we
> are not sure is true.
>
> **From TMDB**
> Dates, trailers, production changes and where to watch, from The Movie Database. We have seen no
> outlet report them, and dates can change.
>
> **Listed on TMDB, not verified**
> Cast, crew, studio and franchise changes. Anyone can edit these on TMDB, nobody has checked them,
> and some are soon reversed.

**D-4. The short notes under the headings stay.** They carry the warning where it is needed. The
panel only explains them.

**D-5. The Release dates caption moves into a second panel**, beside that heading:

> **Which dates we show**
>
> US dates, plus theatrical dates in the film's own country. We leave out other countries' dates.

Each row still shows its country, and the site footer still says dates are for the US.

**D-6. The sentence under Follow is shorter**: "Find out when this film gets a date, changes it, or
can be watched at home." It stays plain text.

**D-7. It shows to people who follow nothing.** The rule is what someone follows now, of any type.
We do not store whether they ever followed something.

| Access state | Sentence |
|---|---|
| `anonymous` | shown |
| `locked` | shown |
| `hinted` | hidden |
| `ready`, follow list loading or failed | hidden |
| `ready`, follow list empty | shown |
| `ready`, follows anything | hidden |

- The server sees only `anonymous` and `hinted`, and both renders already differ by the timeline
  hint. Requests with the hint already bypass the edge cache, so the cache does not change.
- Someone's first follow hides the sentence at once, and removing their last one brings it back.

## Rejected

- **A button on every group heading** (the ticket). All updates loads three days of about three
  groups, so about nine identical buttons and nine more per "View more". NEU-3085 then removes those
  headings from film and entity pages.
- **A button on the first of each group only.** Later headings look the same and would have none.
- **A panel that explains each heading.** It is longer, repeats the "not verified" warning, and
  needs rewriting for NEU-3085.
- **"No outlet has reported them yet."** "Yet" promises a story, which is why NEU-3082 retired the
  old heading.
- **Keeping the date caption printed.** ADR-0024 asked for it, but the rows already name their
  country.
- **A second cookie saying the reader follows something.** It would spare one small group a single
  jump, at the cost of a cookie to write, clear and test.
- **Hiding the sentence from everyone with access.** A new subscriber who follows nothing would
  miss it.
- **"Moves or comes home"** (the ticket). A newcomer has to work out both phrases.
- **A hover tooltip.** It does nothing on a phone.

## What changes

Frontend only. No API, database, cookie, setting or digest change. Paths are under `frontend/src/`.

- **New `components/ui/info-button.tsx`**, on `@radix-ui/react-popover`, as `AccountMenu.tsx` is. It
  takes the button's name, the panel's title and its content.
  - The panel is a dialog to a screen reader, so its title names it.
  - The panel holds nothing focusable, so focus goes to the panel itself.
  - Use a negative margin to keep the 44-pixel box from growing the line. Use Radix's
    `collisionPadding` and its available-height variable for the edges. The panel must sit above the
    sticky header (`z-40`).
  - The button is a **sibling** of the heading, never inside it, so the heading's name is unchanged.
- **New component for the updates panel**, used by all four places, so the text exists once. Take the
  second and third entry names from `TRUST_NOTES` and the first from `UPDATE_GROUP_LABELS`, so they
  cannot drift from the notes.
- **`GlobalFeed.tsx`, `TimelinePage.tsx` (`TimelineHeading`), `EventTimeline.tsx`,
  `EntityActivity.tsx`**: add it. On My feed it stays with the title, at the far side from the "All
  updates" link.
- **`ReleaseDates.tsx`**: the caption becomes the second panel.
- **`components/follow/access.tsx`**: the new `FOLLOW_CUE`, and its comment, which says it reads in
  every access state. The `FollowAccess` comment says only the home page and the nav act on `hinted`;
  the sentence now does too. D-7's rule is one hook in `components/follow/`.
- **`FilmHeader.tsx`**: use that hook. `FollowButton` already reads the follow list, so there is no
  new request.
- **`CLAUDE.md`**, *SSR-safety invariant*: "only the home page and the nav act on that" gains the
  follow cue.

Written with this spec, to land in the same PR:

- `CONTEXT.md`: **Info panel** and **Follow cue** are new. **Trust note**, **Timeline hint** and
  **Access state** are updated.
- The amendments to ADR-0024 and ADR-0026.
- The NEU-3086 row in the project spec.

## Acceptance criteria

| # | Criterion | Verified by |
|---|---|---|
| 1 | The button opens by click, Enter and Space, and not by hover. Escape closes it and returns focus, and a click outside closes it | `info-button.test.tsx` |
| 2 | The button has a name that says what it explains, and the panel is named by its title | `info-button.test.tsx` |
| 3 | The updates panel is on all four kinds of page, once each, with D-3's text. My feed has it while loading and when empty. A film or entity page with no updates has none | component tests for each of the four files |
| 4 | Heading names and levels are unchanged | the existing tests by heading name |
| 5 | Release dates prints no caption, and its panel has D-5's text | `ReleaseDates.test.tsx` |
| 6 | The sentence follows every row of D-7's table, a failed follow list included, and changes on a first follow and a last unfollow | `FilmHeader.test.tsx` |
| 7 | The server render has the sentence without the hint and not with it, and neither causes a hydration warning | a film page server-render test with and without the hint; production check 3 |
| 8 | The button's box is at least 44 by 44, and the panel stays inside a screen 390 wide, at every place | measured in a browser before the PR, with the numbers in it; production check 1 |

`FilmHeader.test.tsx` has tests that expect the sentence as soon as the Follow button appears for a
reader with access. It now waits for the follow list.

jsdom has no layout, so criterion 8 cannot be a unit test.

**Production checks, right after deploy**, in a browser at 390 × 844:

1. On `/feed`, a film page with updates and dates, and a studio page with activity: tap each button.
   The panel opens inside the screen, and closes with a tap outside. Then open and close one by
   keyboard.
2. Signed out, a film page shows the new sentence. Signed in as an account that follows something,
   it does not, and nothing under the Follow button moves as the page loads.
3. In both cases the browser console shows no hydration warning. The page signed out has
   `X-Backlotter-Cache: HIT` or `MISS`, and signed in `BYPASS`, as today.
4. My feed, signed in, has the button beside its title.

Nothing here waits for a scheduled run or for new data, so there is no validation ticket.

## Out of scope

- The locked follow button's own tooltip.
- The flat list on film and entity pages (NEU-3085). **For that ticket:** the button sits beside the
  section title, so it survives. Its first entry is named "In the news", which those pages will no
  longer show as a heading. Check that the name still makes sense there.
- The line about following an actor (NEU-3087).
- Text and tap sizes elsewhere (NEU-3088).
- Any explanation in the digest. It keeps its notes.

## Known limits

- **A reader far down the page has only the short note**, and must scroll up for the panel.
- **The page can still jump in three small cases:** a reader with access who follows nothing, whose
  sentence appears late; a hint left by a session that has expired; and a first load on a device that
  has no hint yet, where the sentence goes away.
- **A reader whose access lapsed sees the sentence** even if they still have follows, because the
  site does not read the follow list for them.
- **With JavaScript off the panels do not open.** The notes, the country on each date and the footer
  still show.
