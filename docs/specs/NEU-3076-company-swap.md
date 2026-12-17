# NEU-3076 — A production company swap is one update, or none

**Ticket:** NEU-3076 · **Story:** NEU-3097 · **Project spec:** `bl-ux-audit-fixes-project-spec.md`
(UX-2 to UX-4, UX-6 and UX-7 apply) · **Blocked by:** NEU-3066 (shipped) · **Blocks:** nothing ·
**ADRs:** none changes. 0002, 0014, 0019, 0021 and 0022 stand. EF-5 of
`bl-entity-follows-project-spec.md` gains a third event type.

Written by `/personal:planit NEU-3076` on 2026-12-16, from an interview with Tom. Where this file
and the ticket differ, this file governs.

## Problem

When a TMDB edit replaces one production company with another, the studio's followers get two
unrelated updates: one company is now listed, another is no longer listed. Often both names are the
same group, so nothing happened.

**Evidence.** From the local catalog, 2026-09-24 to 2026-12-14. The ticket counted 165 on
production.

| Measured | Count |
|---|---|
| Observations that published both a joining and a leaving card for one film | 167 |
| … one company for one, before any grouping | 104 |
| Pairs of cards that look like a swap but came from different observations | about 10 |
| Films with more than one swap | 4 |
| Companies with a parent in TMDB, of 527 asked | 4 |
| … swaps that the parent field links | 0 |

All 167 are in `NEU-3076-known-swaps.csv`, with the outcome this spec gives each.

## Terms

- An **observation** is one ingest of one film. All its `film_company_change` rows share one
  `changed_at`, because they are written in one transaction.
- A **company swap** is one observation in which a film both gains and loses a company.
- A **company group** is a set of companies we treat as one for this purpose.

## The rule

**D-1. Two companies are the same group** when either holds:

1. They are in one entry of the **known groups** list below, matched by TMDB company id.
2. Their names are equal once filler words are dropped. To compare: strip accents (NFKD), casefold,
   split on `\w+`, drop the filler words, and compare the remaining words in order. If nothing
   remains, compare all the words.

Filler words: `a and cinema co companies company content corp corporation entertainment
entertainments film films gmbh group inc independent international limited llc ltd media motion movie
movies of picture pictures production productions pvt studio studios the`

**D-2. Same-group changes publish nothing.** Within one observation, a company that left and a
company that joined cancel out when they are the same group. This is not one for one: Atomic Monster
and Blumhouse Productions leaving as Blumhouse Atomic joins is nothing at all.

**D-3. What is left decides the card.**

| Left over in the observation | Published |
|---|---|
| nothing | nothing |
| some joined and some left | one `company_replaced` card, however many are on each side |
| only joined | `company_attached`, as today |
| only left | `company_removed`, as today |

A company that joins with none leaving is unaffected, even when its group is already on the film.

**D-4. The wording.** The verb and the noun follow the side that arrives:

> Marc Platt Productions replaces New Regency Pictures as a production company.
> Nord-Ouest Films replaces Cine Nomine and Same Player as a production company.
> Eagle Vision and Hero Squared replace Lionsgate as production companies.

Names are in name order, as in the cards today. The film is never named. The ticket's own example, Sky
Cinema replacing Sky, publishes nothing: "cinema" is a filler word, so D-1 calls them one company.

**D-5. Both studios' followers and pages get the card**, through My feed, the digest and the entity
page. Someone who follows both sees it once under each, as any card that names two followed studios
(ADR-0022). It is **follower-only** until a trade reports it (NEU-3066), then it shows everywhere.

**D-6. No time window.** Only changes from the same observation pair up. Changes a day or more apart
stay two cards.

**D-7. No rule for films that keep flipping.** Of the four films with more than one swap, only
Helldivers went back and forth, between Sony and Columbia, and D-2 silences that. The others were
relabels or different companies each time.

**D-8. A swap undone inside the 72-hour hold publishes nothing.** Half of this does not work today:
a company that leaves and returns inside the hold publishes "now listed" (3 known cases). This
ticket closes that gap for every company change, not only swaps.

**D-9. A swap card supersedes, and is never superseded.** It marks the earlier `company_attached`
card of each company that left, as a `company_removed` card does. Nothing marks the swap card
itself: entity pages drop superseded cards, and it is also the only record that the old studio left.

### The result on the 167 known swaps

| Outcome | Count |
|---|---|
| Nothing | 93 (48 by name alone, 45 need the list) |
| One "replaces" card | 64 (26 one for one, 38 uneven) |
| A plain joined card | 8 |
| A plain left card | 2 |

So 334 cards become 74. Every silenced pair was read by eye. Camelot Films and Camelot Media, and
Medan Pictures and Medan Productions, are the only ones that could not be confirmed as one company.

### Known groups

| Group | Company ids |
|---|---|
| Sony | 34 and 82346 Sony Pictures, 5 Columbia Pictures, 559 TriStar Pictures, 3287 Screen Gems, 58 Sony Pictures Classics, 2251 Sony Pictures Animation, 11341 Stage 6 Films |
| Disney | 2 Walt Disney Pictures, 6125 and 158526 Walt Disney Animation Studios, 3 Pixar, 420 Marvel Studios, 1 Lucasfilm, 127928 20th Century Studios, 25 20th Century Fox, 141821 20th Century Animation, 127929 Searchlight Pictures, 43 Fox Searchlight Pictures |
| Universal | 33 Universal Pictures, 10146 Focus Features, 6704 Illumination, 521 DreamWorks Animation |
| Amazon MGM | 210099 Amazon MGM Studios, 20580 and 208240 Amazon Studios, 21 Metro-Goldwyn-Mayer, 41 and 267168 Orion Pictures, 60, 242583 and 242584 United Artists |
| Paramount | 4 Paramount Pictures, 24955 Paramount Animation, 96540 Paramount Players, 304345 Paramount Primal, 82819 Skydance Media, 115416 and 179999 Skydance Animation, 173807 Skydance Sports, 316741 Skydance Sports Entertainment |
| Warner Bros. | 174 Warner Bros. Pictures, 17 Warner Bros. Entertainment, 257419 Warner Bros. Pictures Animation, 12 New Line Cinema, 184898 DC Studios |
| Blumhouse | 3172 Blumhouse Productions, 76907 Atomic Monster, 314016 Blumhouse Atomic |
| Lionsgate | 1632 Lionsgate, 216653 Lionsgate India, 8147 Entertainment One |
| Artists Equity | 187968 Artists Equity, 315089 Artist Equity Independent Pictures |
| STX | 47729 STXfilms, 270158 STX Entertainment |
| Globo | 205328 Globoplay, 46430 Estúdios Globo |
| UFA | 24307 UFA Fiction, 314619 UFA Mitte |
| Onassis | 132155 The Onassis Foundation, 187189 Onassis Culture |
| ICA | 296849 ICA Portugal, 16418 Instituto do Cinema e do Audiovisual |
| Latvian Academy of Culture | 100382 latvian academy of culture, 127616 Latvijas Kultūras akadēmija |
| Filmiki | 150829 Filmiki Productions, 64210 Filmiki Etairia |

The majors beyond the observed pairs were Tom's choice. The accepted cost is that a film moving from
Searchlight to 20th Century publishes nothing.

## Rejected

- **TMDB's parent company field.** 4 of 527 companies have one, and Columbia's is empty. It links
  none of the 167 swaps, and would cost a new TMDB call per company.
- **TMDB's homepage field.** It adds only Sony and Columbia to what names find.
- **Names only.** 48 silent instead of 93, and Helldivers would still publish every flip.
- **Matching when one name starts with the other.** With the list in place it changes 1 of the 167,
  and it treats Universal Pictures and Universal Music Group as one.
- **The list in the database, with an admin page.** It changes a few times a year at most. Code
  gives it review and a test.
- **One for one swaps only.** 38 of the 64 remaining swaps are uneven and would stay two cards.
- **Pairing when the page renders.** The digest and the follow rules work on events, so each would
  need the same logic (from the ticket).
- **Reusing `company_attached` for the card.** "The last card about this company says whether it is
  on the film" is how the sweep avoids repeats, and the company that left would read as attached.

## Implementation

**Company groups: new module `src/upmovies/catalog/company_group.py`.** Pure, no database: the
filler words, the known groups, and `same_company_group(a, b)` over `(id, name)`. A duplicate id
across two groups fails a unit test.

**Event type: `company_replaced`** (`COMPANY_REPLACED_EVENT_TYPE` in `news/catalog_events.py`).

- Append it to `COMPANY_EVENT_TYPES`. Attached and removed keep positions 0 and 1, which
  `_Organisation.attach_type` and `detach_type` read. `FOLLOWER_ONLY_EVENT_TYPES` and the entity
  branches pick it up from there.
- Add it to `ck_event_type` on the model and in a hand-written migration. The downgrade deletes
  these cards first, as `d3f5a81c6b47` does.
- **Not** in `link/cluster.py`'s `_VALID_TYPES`, `CATALOG_EVENT_TYPES`, or `attachment_confirm`'s
  `_ORGANISATION_CARD_KINDS`. Only the sweep raises it. A trade story about a swap still reads as
  `company_attached` or `company_removed`.
- `public/arc.py`, `_EVENT_STAGE`: `announced`, as for `company_attached`, since a studio joined.

**Which side each company is on: `news/subject_key.py`.** The card carries `company:<id>` for every
company on both sides, so the delivery join needs no change. Each company that left also carries
`company_left:<id>`. `company_ids_in` does not match that prefix. Add a reader that returns the
arrived ids and the left ids.

**The sweep phase: `ingest/sweep/company_events.py`.** In this order:

1. Load every change row in the window, including rows already stamped by a story. Then drop
   same-group pairs per `(film_id, changed_at)` (D-2). Stamped rows take part so that a story about
   Columbia joining does not leave a lone "Sony is no longer listed". Then drop the stamped rows.
2. Mark round trips. `mark_window_attachments` stays, and gains its mirror for D-8: an `added` row
   is a **return** when the first row for that film and company is a `removed`. Because step 1 comes
   first, a silent swap never marks a later real departure.
3. Read history for step 2 one hold (`SWEEP_CREDIT_QUARANTINE_HOURS`) further back than the backlog.
   Otherwise a return at the end of the hold can mature after its departure has left the window.
   Only backlog rows may card.
4. Quarantine and the burst check, unchanged.
5. `_uncarded_changes`, now **before** grouping. `_latest_company_event_types` reads a swap card as
   attached for the companies that arrived and removed for those that left. Drop a return whose
   company has no card, mirroring the `attached_in_window` rule.
6. Group what survives, per film. An observation with both directions left is one swap card, dated by
   its `changed_at`. Everything else groups by film and type, as today.

If only one half survives steps 4 and 5, it cards as a plain change. So the deploy cannot repeat
cards already published as two.

`supersede_prior_company_cards` gets the ids that left. Its target stays `company_attached` (D-9).

Add `same_group` to `CompanyEventResult`: the rows dropped in step 1. Report it in the log line and
in the companies clause of `sweep/summary.py`, since a wrong list entry would otherwise be invisible.

**Text: `synthesize/deterministic.py`.** A `CompaniesReplaced(arrived, left)` change and its
renderer, reusing `_join_names` and `_company_noun`. Bump `TEMPLATE_VERSION` by one (UX-2).

**First association: `app/follow_queries.py`.** The organisation arms ask whether an earlier card
already told a studio's followers that it joined or left. A swap card counts as an attach card for a
company that arrived and as a detach card for one that left, in all three places: the earlier attach
card, the latest attach card, and the detach card since then. Put it in one helper beside
`_card_names_organisation`. Without it, a trade story days after a swap would tell the same followers
again.

**Labels (UX-3), both sides in one PR:**

| File | Change |
|---|---|
| `frontend/src/components/film/labels.ts`, `digest_sender.py` `DIGEST_BEAT_LABELS` | `company_replaced: "Studio replaced"` |
| `frontend/src/lib/feed-groups.ts`, `digest_sender.py` `_UPDATE_GROUP_OF_EVENT` | `studio_franchise` |

Either deploy order works (UX-6): an older frontend puts the card under Other updates, and the first
one appears only after the next sweep.

**Docs, written with this spec:** in `CONTEXT.md`, the new terms **Company swap** and **Company
group**, with changes to **Superseded** and **Follower-only**. Ship them, the project spec's row and
the CSV in the same PR. Update the phase's module docstring, and the comments on
`COMPANY_EVENT_TYPES` and `FOLLOWER_ONLY_EVENT_TYPES` that call the types a pair or name this ticket.

## Acceptance criteria

| # | Criterion | Verified by |
|---|---|---|
| 1 | The rule gives 93 nothing, 64 replaced, 8 attached and 2 removed on the known swaps, row by row | new `tests/unit/catalog/test_company_group.py`, over a copy of the CSV in `tests/fixtures/` |
| 2 | Universal Pictures and Universal Music Group are not one group; two names made only of filler words are compared whole; no id is in two groups | same file |
| 3 | A swap between unrelated companies makes one `company_replaced` card, and no attached or removed card. Covered for one for one, one for two, two for one and two for two | `tests/integration/ingest/sweep/test_company_events.py` |
| 4 | A swap inside a group makes no card, by list and by name. A same-group pair beside one other arrival makes one `company_attached` card for that arrival | same file |
| 5 | A company that joins with none leaving makes a normal card, also when its group is already on the film | same file |
| 6 | A swap undone inside the hold makes no card. A company that leaves and returns inside the hold makes none. Undone after the hold, it makes a second swap card | same file |
| 7 | A second pass over the same window makes no new card, and neither does a pass over a swap already published as two cards | same file |
| 8 | After a silent swap, the new company leaving alone makes a `company_removed` card | same file |
| 9 | A swap supersedes the leaving company's `company_attached` card. A later departure of the arrived company leaves the swap card published | same file |
| 10 | Followers of either studio get the card in My feed, the digest and on both studios' pages. Someone who follows only the film does not, until a story joins it | `test_timeline.py`, `test_notify_pass.py`, `test_digest_sender.py`, `test_public_entity_events.py` |
| 11 | After a swap card, a trade story about the same departure reaches nobody who already had it through the studio | `tests/integration/app/test_follow_queries.py` |
| 12 | The sentence is right for each shape in D-4 | `tests/unit/synthesize/test_deterministic.py` |
| 13 | The label and group exist on both sides | `labels.test.ts`, `feed-groups.test.ts`, `test_digest_ranking.py` |
| 14 | The migration matches the model and round-trips | `tests/integration/test_migrations.py` |
| 15 | In production the rule holds | the checks below |

**Production checks, right after deploy:**

1. In a Python shell in the deployed backend container, render `CompaniesReplaced` for Marc
   Platt Productions and New Regency Pictures, and call `same_company_group` for Sony Pictures (34) and Columbia Pictures (5).
2. Start the sweep by hand from Prefect instead of waiting for its schedule. Its summary reports a
   `same_group` count.
3. Query for the property itself: no film has a catalog `company_attached` and a catalog
   `company_removed` card with the same `occurred_at`, both created since the deploy.

Check 3 passes on an empty result too. Under this rule a "replaces" card comes less than once a day
(64 in 81 days), so one sweep may hold none. The integration tests stand in for seeing one (UX-7).
Nothing here waits, and no validation ticket is needed.

## Out of scope

- Rewriting or removing the swap cards already published.
- Franchise moves, which also publish two cards. They churn far less (NEU-3066, D-3).
- Holding changes longer on films whose credits keep flipping (NEU-3078).
- Telling a studio's followers about films of other companies in its group. A follow is still of one
  TMDB company.

## Known limits

- **A wrong or missing group is a code change.** A missing one publishes a "replaces" card that says
  little. A wrong one hides a real change, and only the `same_group` count shows it.
- **After a silent swap, an older card keeps the old name.** If "Sony Pictures is now listed" was
  published and Columbia then silently replaced it, that card stays as it is.
- **The burst check can split a swap.** If a company joins 100 or more films in a day, its arrivals
  are held and the departures publish alone, as they do today.
- **A story that reports only one side splits the swap too.** The story's card covers that side, and
  the other publishes as a plain change. It has not happened in the 167.
