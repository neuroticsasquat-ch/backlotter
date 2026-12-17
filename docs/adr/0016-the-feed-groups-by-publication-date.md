# The feed groups by publication date, not by when the change occurred

**Status:** accepted

## Context

`field_events` sets `Event.occurred_at` to the time the underlying change happened, and
`Event.created_at` to the time we wrote the row. For a story-triggered event the two are close.
For a catalog-sourced event (ADR-0014) they are not: the sweep reads a window of
`catalog.film_field_change` rows, so a change TMDB recorded a week ago can be published today.

Every public surface uses `created_at`:

- `public/service.py::get_feed_grouped` — the day heading is
  `cast(func.timezone("UTC", Event.created_at), Date)`
- `public/service.py::get_film` — the film timeline orders by `Event.created_at.asc()`
- `public/service.py::get_feed` — the flat feed orders by `Event.created_at.desc()`
- `EventOut` does not expose `occurred_at` at all

On 2026-08-11 the first sweep with the directors tranche live carded 77 catalog-sourced events
covering the previous 7 days of field changes. The homepage rendered all of them under a single
heading — *"tuesday, august 11, 2026 — Show all 74 updates"* — against 1–5 updates on each
surrounding day, and a film-page card read *"tuesday, august 11, 2026"* for a change whose
`occurred_at` was 2026-08-04. That reads as a bug on sight, and was nearly "fixed" as one. This
ADR exists so it is not.

## Decision

**`created_at` is the axis for every public surface. Do not change it to `occurred_at`.**

The front page is a **publication log**: "latest updates" means updates newly published to the
site, not events newly occurred in the world. Grouping by `occurred_at` would scatter a day's
newly-published events backwards into dates a returning reader has already scrolled past, so
genuinely new information would arrive already buried.

The same axis is the right trigger for **watchlists and notifications**. Publication is the
moment there is something to tell a reader about. Keying a notification off `occurred_at` means
either firing today for something dated last week, or — under any "only notify on recent events"
rule — firing nothing at all for a backdated event that is, to the reader, brand new.

The 2026-08-11 pile-up is a **one-time migration artifact**. The sweep runs daily, so in steady
state `occurred_at` and `created_at` differ by at most a day and the two groupings are
indistinguishable. Any future backfill or catalog tranche will produce the same one-day spike,
and that is the designed behaviour: a backfill *is* a publication event.

## Considered alternatives

- **Group by `occurred_at`.** Rejected — buries new information under dates the reader has
  already passed, and breaks the notification trigger described above.
- **Group by `occurred_at` but re-sort backdated events to the top.** Rejected: this is
  `created_at` ordering with an inconsistent date label stapled on.
- **Suppress or spread the backfill spike across the days it covers.** Rejected: it fabricates a
  publication history that did not happen, and the spike is one-time by construction.

## Consequences

- A backfill, a new catalog tranche, or any sweep that widens its lookback window will land as
  one tall day on the homepage. Expected, not a defect. NEU-1123 tracks sizing that window.
- A card published today about a change that occurred a week ago carries no indication of the
  gap: the body reads *"Release date moved from X to Y"* with no date qualifier. Harmless at a
  one-day lag.
- **Residual, deliberately left open.** If some future source produces materially backdated
  events as a routine matter, the fix is to **disclose `occurred_at` on the card** — not to
  regroup the feed. `FeedItem` already carries `occurred_at`; `EventOut` does not, and nothing
  in the frontend renders it. That is the work, if it is ever wanted.

## Amendment — NEU-1204 (2026-08-29): the film page is an event log, not a publication log

The decision above is restated for the **feed** only. A single film's own timeline answers a
different question — "what happened on this film and when" — not "what's newly published." When a
reader has already navigated to a film, there is no scroll-past-the-latest problem and no
publication-batch mental model; a backfilled removal showing up under the day TMDB actually
removed the credit is more correct, not less. The notification trigger continues to key off
`created_at` regardless and is unaffected by how the film *page* groups.

Two changes, both scoped to display ordering:

- **Film detail page (`get_film_detail`): day grouping moves to `occurred_at`.** An event with
  `occurred_at` Aug 25 and `created_at` Aug 28 now appears under the "Aug 25" heading on the film
  page (it did under "Aug 28" before). Within each day, events order by
  `occurred_at ASC, created_at ASC, id ASC`.
- **Grouped feed (`get_feed_grouped`): day grouping stays `created_at` (this ADR, unchanged).
  Within-day event ordering moves to `occurred_at ASC, created_at ASC, id ASC`, so events within
  one publication batch read in true chronological order rather than publication order.

**Consequence — cross-surface divergence is deliberate.** The same event may appear under
different day headings on the two surfaces (e.g. "Aug 28" on the feed, "Aug 25" on the film page).
This is the direct result of "feed = publication log, film page = event log" and is not a defect.

The flat `/feed` endpoint is unused by the frontend and left on its original `created_at` ordering;
it is a known inconsistent surface.

The original residual above (disclose `occurred_at` on the card via `EventOut`) stays open for a
future per-card-display ticket; with the film page grouped on `occurred_at`, the day heading
already is the occurred date there, so per-card disclosure is redundant on the film page and
deliberately publication-day on the feed.

## Amendment — NEU-1346 (2026-09-17): the residual is closed, `EventOut` exposes `occurred_at`

The residual left open above is now taken up. `EventOut` carries `occurred_at` alongside
`created_at` on both read paths (`get_film_detail`, `get_feed_grouped`), so a card can disclose
when the beat actually happened — the "first seen <date>" line on the film page (project spec D-9).

**No ordering changed.** `created_at` is still the feed's grouping and sort axis, the film page is
still grouped and ordered on `occurred_at` per the NEU-1204 amendment, and the flat `/feed`
endpoint is untouched. This amendment is about disclosure only: the earlier statement in Context
that "`EventOut` does not expose `occurred_at` at all" no longer holds, and nothing else in this
ADR is affected.

## Amendment — NEU-1123 (2026-12-03): a tranche does not spike, and the steady-state lag is four days

Two statements above were predictions, and the window measurement
(`docs/measurements/2026-12-03-neu-1123-event-lookback-window.md`) corrects both. Neither changes
the decision: `created_at` stays the feed's axis.

- **"Any future backfill or catalog tranche will produce the same one-day spike."** A backfill
  does. A tranche does not. 4,825 films were admitted on 2026-08-15 and 2026-08-16, the two days
  after the cast tranche opened, and no event was carded on any of them that day, because a
  film's first observation is a baseline (project spec §5.3) and an admitted film brings no
  change history with it. The one-day spike needs a carder that reads history older than itself.
  Three have opened that way, on two days: status on 2026-08-11, and cancellations (4 events) and
  franchises (3) on 2026-09-24.
- **"In steady state `occurred_at` and `created_at` differ by at most a day."** True of status
  and release-date events. Since the quarantine went live in late September (NEU-1368,
  ADR-0017), a credit, studio or franchise event is published about four days after the change
  it records, every day. That is the routinely backdated source the residual above anticipated,
  and the NEU-1346 amendment had already made `occurred_at` available to the card.

`SWEEP_EVENT_LOOKBACK_DAYS` is held at 7 by the same measurement. Widening it would still land as
one tall day, as the Consequences say.

## Amendment — NEU-3085 (2026-12-16): an entity page's Recent activity is an event log too

A studio, franchise or person page now dates and orders its updates by `occurred_at`, as the film page
has since NEU-1204. The feed, My feed, the digest and notifications stay on `created_at`.

The reason is the one NEU-1204 gave: the reader chose this page, so there is no feed to scroll past.
What made it pressing is the four-day lag the NEU-1123 amendment measured. These pages showed the
publication day as a heading and "first seen" with the other date, on 73 of 82 updates sampled, while
the film page one tap away showed only the second.

- **One date per row.** The "first seen" line of the NEU-1346 amendment is gone. Where it was shown,
  the row's own date is now that date.
- **The API still pages on `created_at`**, and the browser sorts what it has loaded. Past 100 updates
  a later page can slot rows in above ones already shown. The largest page found has 23.
- **My feed and a studio page can date the same update days apart.** As between the feed and the film
  page, that is deliberate.

**Rejected:** `created_at` on entity pages, which disagrees with the film page each row links to; and
both dates on a row, which puts two on nearly all of them.
