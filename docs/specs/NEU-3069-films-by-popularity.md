# NEU-3069 — Films in a day come in popularity order

**Ticket:** NEU-3069 · **Story:** NEU-3093 · **Project spec:** `bl-ux-audit-fixes-project-spec.md`
(UX-4 to UX-7 apply) · **Blocked by:** nothing · **Blocks:** NEU-3084 (five films per group) ·
**ADRs:** 0016 (the feed groups by publication date), 0022 (a timeline row is keyed by its
reach). Neither changes.

Written by `/personal:planit NEU-3069` on 2026-12-16, from an interview with Tom. Where this file
and the ticket differ, this file governs. They differ on one point: the ticket's second step, kind
of update, is gone (D-1).

## Problem

Within a day, films are listed by title. A major film's new date can sit below a dozen films few
readers know, and NEU-3084's limit of five would pick them by the alphabet.

**Evidence.** On production on 1 December, Clayface (popularity 28.6) got a US date. Film updates
would list 49 films that day, and the first five by title have popularities of 4.2, 0.7, 2.5, 0.5
and 0.8.

The orders also disagree today:

| Surface | Order within a group |
|---|---|
| `/feed/grouped` and the timeline's title rows | most significant update, then title |
| All updates and My feed, on screen | title: `splitByNewsBacked` sorts again and discards the backend's order |
| The digest's film rows | most significant update, then title |

**History.** The backend ordered by popularity from 2026-06-24 (NEU-370) to 2026-08-25, when
`181f67e` switched it to titles. Neither the commit nor a ticket says why.

## Decisions

**D-1. The order is popularity, highest first.** Ties go to the natural title, then the title
casefolded, then `tmdb_id`. A film with no popularity comes last. One film has one place in a day,
the same under every heading.

Kind of update is dropped as a step. Popularity is a decimal, and over 31 production days it tied
inside a day's group twice, so the step would almost never run.

**D-2. It uses the film's popularity now, not at publication.** A past day may therefore reorder
when the sweep or the daily job refreshes TMDB. Between 14 and 16 December the top five changed in
31 of 86 groups of more than five films, and the leader in 13. This is accepted:

- Pages count whole days, so "View more" can neither repeat nor skip a film because of it.
- The digest goes out after the daily job, so it agrees with the site until the next refresh. An
  old mail may differ from the page.

**D-3. In the news uses the same order.** The number of outlets plays no part.

**D-4. The backend sorts, and the frontend keeps the order it is given.** No field is added to the
API. Film rows are no longer sorted in the browser, so the server render and the first client
render agree by construction (UX-5).

**D-5. My feed's People, Studios and Franchises blocks do not change.** They sort by the followed
name, and the lines inside an entity row by film title, on the site and in the digest.

**D-6. The weekly digest uses the same order** over the week's film entries.

**D-7. The digest's lead film is still the one with the most significant update.** Popularity
replaces the title for ties. The subject may name a film that is not the mail's first row: the
reader follows everything in the mail, so what happened says more than how known the film is.

**D-8. The intro reads "The day's biggest film news and updates."** It ships in the same PR.

### Approved on three production days

Approved by Tom on 2026-12-16. The headings are M2's planned ones; popularity is as of that day.

| Day | Group | Films | First five |
|---|---|---|---|
| 16 Dec | In the news | 5 | Narnia: The Magician's Nephew 17.1 · The Young People 3.7 · Curse of Undead 0.3 · Halo'd 0.1 · Papo 0.0 |
| | Film updates | 32 | Red, White & Royal Wedding 3.8 · Kochschule Schwarz 3.5 · Nayyi Navelli 3.4 · I Play Rocky 3.3 · Vāranāsi 3.1 |
| | Cast and crew | 20 | Sonic the Hedgehog 4 40.0 · How to Train Your Dragon 2 16.2 · Lords of War 4.1 · Parwaana 1.2 · Lalkaara 1.2 |
| | Studio and franchise | 13 | Mayan - Chapter 2 2.3 · Suriya 49 2.1 · Time Out 1.4 · For Better And For Worse 1.2 · Full Moon 1.2 |
| 9 Dec | In the news | 13 | Sonic the Hedgehog 4 40.0 · Godzilla x Kong: Supernova 17.3 · Painter 4.0 · Compassionate Release 2.6 · Scream 8 2.1 |
| | Film updates | 26 | Werwulf 22.5 · Spider-Man: Beyond the Spider-Verse 18.8 · Painter 4.0 · CoComelon: The Movie 3.4 · Vāranāsi 3.1 |
| | Cast and crew | 10 | Panic Carefully 4.9 · Chor Nikal Ke Bhaga 2 2.2 · Golightly 1.9 · Montjoie 1.1 · Devotion 1.1 |
| | Studio and franchise | 15 | Panic Carefully 4.9 · The Chosen Crucifixion 2.8 · HELLin 1.2 · Montjoie 1.1 · Wanda 1.1 |
| 1 Dec | In the news | 8 | Star Wars: Starfighter 8.7 · Man of Tomorrow 5.6 · The Summer I Turned Pretty: The Movie 1.9 · Martha & Muhammad 1.9 · Untitled Superman Sequel 0.6 |
| | Film updates | 49 | Clayface 28.6 · Double Trouble 5.3 · The Apothecary Diaries: The Late Lady's Treasure 4.2 · Our Fault: London 3.5 · The Influencer Project 3.0 |
| | Cast and crew | 59 | King 16.1 · Ice Age: Boiling Point 12.4 · The Nightingale 4.4 · Above the Below 3.9 · Teenage Mutant Ninja Turtles: Mutant Mayhem 2 3.0 |
| | Studio and franchise | 30 | the eternal sunshine tour 1.6 · Das verrückte Labyrinth - Der Kinofilm 1.4 · Vanitha Mess 1.2 · Tyler Perry's Madea's Family Affair 1.1 · Wanda 1.1 |

## Rejected

- **Popularity in bands, then kind of update.** It would make the kind count: the top five of Film
  updates changes on 17 of 27 days, the leader on 5. But a film's place would then depend on the
  heading, and the band edges are arbitrary.
- **Storing popularity on each update at publication.** Past days would hold still, at the cost of
  a migration, a change wherever updates are created, and a backfill with today's values, because
  no history is kept.
- **Most outlets first in In the news.** It changes the leader on 5 of 24 days, but 100 of 143 film
  rows had one outlet, and it is a second rule.
- **Sending popularity and sorting in the frontend.** The digest is built in the backend, so the
  rule would exist twice.
- **Number of followers** (from the ticket). Most films have none.

## What changes

### Backend

- **One sort key, used by the feed and the digest.** A new pure module, `public/film_order.py`,
  holds `film_order_key(popularity, title, tmdb_id)` and `natural_title`, which moves there from
  `digest_sender.py`.
- **`public/service.py`, `_film_day_items`.** Select `Film.popularity` and sort the film-day rows by
  day, newest first, then the key. The sort by `event_stage_rank` goes, and so does
  `_natural_title_col`, which has no other caller. `get_feed_grouped` and `get_timeline` both build
  film rows here, so both get the order. `_entity_day_items` does not change.
- **`app/services/digest_sender.py`.**
  - `DigestFilm` gains `popularity`, filled in `load_lines`.
  - `film_row_key` becomes the shared key. That covers the daily, the weekly, In the news and each
    update type.
  - `rank_films` sorts by significance, then the shared key.
  - `DigestFilm.sort_key` (the title) stays for the lines inside an entity row (D-5).
- The poster strips need no change: they follow reading order, on the site and in the mail.
- `top_event_type` and `event_types` do not change.

### Frontend

- **`lib/feed-groups.ts`.** `splitByNewsBacked` only partitions. `compareFilmTitles` stays, because
  `groupByEntity` sorts an entity row's lines with it. The docblocks on `groupByDay`,
  `splitByNewsBacked` and `groupByUpdateType` describe the old order and need correcting.
- **`components/feed/GlobalFeed.tsx`.** `GLOBAL_FEED_STANDFIRST` gets D-8's text.

### Documents

Written with this spec, to land in the same PR: `CONTEXT.md` gains **Film order** and amends
**Lead film**, and the project spec's NEU-3069 row points here.

This replaces the within-group film order in four earlier decisions: NEU-1369's significance order
on the feed, DC-3 of the digest, NR-4 of Not Yet Reported by Type, and FB-6 of Feed by Followed
Entity, for film rows only. Those specs stay as written.

### Deploys land in either order (UX-6)

An older frontend keeps sorting by title. A newer frontend on an older backend shows its
significance order for a few minutes. Neither is an error.

## Done when

**Tests**

- [ ] `film_order_key`: popularity highest first, no popularity last, zero ahead of none, and each
      tie step.
- [ ] `/feed/grouped`: a popular film's casting beats a lesser film's trailer; a day never moves; a
      film in both sections keeps the order in each. This replaces the title and significance tests
      in `test_public_feed_grouped.py`, `test_grouped_within_day_alphabetical_ignores_popularity`
      among them.
- [ ] **One order.** An integration test gives a user title follows on films whose popularity,
      title and significance orders all differ, then asserts that `/feed/grouped`, the timeline's
      film rows and the rendered daily digest list them in the same order, under In the news and
      under one update type.
- [ ] Digest units: the weekly's entries follow the order; the subject keeps significance first and
      breaks a tie by popularity; entity rows and their lines are unchanged.
- [ ] Frontend: `splitByNewsBacked` keeps the input order in both halves; All updates and My feed's
      Films block render films in the order the API sent, with titles out of alphabetical order;
      entity lines still sort by title.
- [ ] Frontend: the intro has the new text.

**After deploy, in one sitting**

- [ ] For the newest day on production, the order of films in `/feed/grouped` matches a query
      ordering that day's films by `catalog.film.popularity`. Run both one after the other, with no
      sweep or daily job in progress.
- [ ] All updates shows that order under each heading, and My feed's Films block does too. The
      browser console shows no hydration warning.
- [ ] The intro has the new text on `/feed` and on `/` signed out.
- [ ] The admin digest preview lists a user's films in the same order. If nobody has queued rows at
      that moment, the integration test stands in (UX-7).

Nothing here waits for a scheduled run, so there is no validation ticket.

## Not in scope

- Limiting how many rows show, and joining a film's rows: NEU-3084.
- New headings: NEU-3082. The order is per film, so it holds whatever the headings are, and the two
  tickets can land in either order.
- The film, person, studio and franchise pages, the calendar, search, and the unused flat `/feed`
  endpoint.

## Known limits

- **Popularity stops updating when we stop refreshing a film.** Of the 1,118 films with an update
  in the month, 205 had not been refreshed for a week or more, 169 of them Released. Their "Now
  available" updates rank by the last value we stored.
- **Popularity is worldwide.** A film well known abroad can lead a day for a US reader. NEU-3089
  holds the US filter, if sorting turns out not to be enough.
