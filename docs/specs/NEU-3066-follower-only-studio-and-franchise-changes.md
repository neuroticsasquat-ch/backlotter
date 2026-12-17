# NEU-3066 — Unreported studio and franchise changes go only to their followers

**Ticket:** NEU-3066 · **Story:** NEU-3092 · **Project spec:** `bl-ux-audit-fixes-project-spec.md`
(UX-4 to UX-7 apply) · **Blocked by:** nothing · **Blocks:** NEU-3082 (headings), NEU-3076 (company
swaps) · **ADRs:** 0019 (amended with this spec); 0016, 0017, 0021, 0022 and 0029 stand.

Written by `/personal:planit NEU-3066` on 2026-12-16, from an interview with Tom. Where this file
and the ticket differ, this file governs.

## Problem

Production companies joining and leaving films fill All updates, film pages and film followers'
updates. Most of it is one company name replacing another on TMDB.

**Evidence.** The ticket's production count: 379 of 1,675 unreported updates in 30 days (23%). From
the local catalog (last event 2026-12-14), which is what the rest of this spec uses:

| Measured | Count |
|---|---|
| Unreported updates, last 30 days of data | 1,596 |
| … company changes | 361 |
| … franchise changes | 33 |
| Film rows that disappear from All updates in those 30 days | 239 of 1,319 |
| Days that All updates would lose entirely, ever | 0 |
| Studio and franchise cards TMDB started, ever | 1,025 |
| … that a story joined later, each more than a day after the card | 4 |

## The rule

**D-1. A follower-only card** is a `company_attached`, `company_removed`, `collection_attached` or
`collection_removed` event with **no linked story**. It is decided from `event_story`, never from
`provenance`. `canceled` and every credit type are never follower-only.

**D-2. Who sees it:**

| Where | Follower-only card | Same card once a story joins |
|---|---|---|
| All updates (`/feed/grouped`, `/feed`) | no | yes, In the news |
| Film page updates | no | yes, In the news |
| My feed, through a title follow | no | yes |
| Digest, through a title follow | no | yes (D-4) |
| My feed and digest, through a follow of that studio or franchise | yes | yes |
| That studio's or franchise's page | yes | yes |
| Sitemap (which films, and `lastmod`) | does not count | counts |
| Last activity of a title follow | does not count | counts |

**D-3. Franchises follow the same rule as companies.** They churn far less (1 of 19 removals came
within a day of a different collection), but M2's shared contract already groups them with
companies, for followers only, and one rule covers both kinds.

**D-4. A film follower's digest gets the card when a trade first reports it**, even if the card was
published days before.

- Only the card's **first** story triggers it, and only for **title** follows. The entity's own
  followers were told when the card was published.
- Nobody is mailed the same card twice: `uq_notification_user_event_kind_channel` already stops it.
- The line sits under the card's original publication day, as it does in My feed (ADR-0016).

**D-5. "Later retracted" keeps its text and loses its link** wherever the link would open a film
page that does not show the correction. Both frontend card components already render plain text
when `superseded_by` is null. The studio or franchise page keeps its link, since it lists both
cards. 30 cards so far.

## Rejected

- **`HIDDEN_EVENT_TYPES`.** It would empty the studio and franchise follows.
- **Putting the rule inside `feed_visible()`.** The entity pages and entity follows read it, and
  they must keep showing these cards.
- **Filtering in the frontend.** The digest has no frontend, and day counts and paging would be
  wrong.
- **Companies only, or franchise joins only.** NEU-3082 would need a group in the main feed for
  about one card a day.
- **Leaving late stories out of the digest** was the recommendation, since it has happened 4 times.
  Tom chose to send them.
- **`story.linked_at` as the join time.** Linking comes before clustering, and 20 of 1,095 recent
  story cards formed more than a day after their story was linked. A link before one notify run and
  a join after it would be missed for good.
- **Keeping the emptied film pages in the sitemap.** It lists films with an update to show. 243 of
  3,280 drop out, and return when something visible happens.

## Implementation

**The rule: `src/upmovies/news/visibility.py`.**

- `FOLLOWER_ONLY_EVENT_TYPES = COMPANY_EVENT_TYPES + COLLECTION_EVENT_TYPES`, from
  `news/catalog_events.py`. A later type of this kind (NEU-3076's swap) must join it.
- `has_story(event=Event)`: `_has_story()` moves here from `public/service.py`, and its importers
  (`service.py`, `digest_sender.py`, `test_entity_event_statement.py`) follow. Keep its explicit
  `correlate`.
- `for_everyone(event=Event)`: `or_(event_type NOT IN FOLLOWER_ONLY_EVENT_TYPES, has_story())`.
  Both take the entity as an argument because D-5 asks about an aliased event.
- `visible_events()`, `region_visible()` and `feed_visible()` do not change. Update the module
  docstring and the comment on `HIDDEN_EVENT_TYPES`: the module now also says who a card is for.

**Readers that add `for_everyone()`:**

| Where | How |
|---|---|
| `get_feed_grouped` | pass `(for_everyone(),)` as the scope to both `_feed_day_window` and `_film_day_items`. The scope already reaches the film rows *and* the event fetch |
| `get_feed` | both the count and the page query |
| `get_film_detail` | the events query |
| `get_sitemap_films` | beside `visible_events()` |
| `follow_reach`, title half | `and_(film_id IN …, for_everyone())`. My feed's day window and title rows, and the notify pass, follow from it |
| `follow_attribution_pairs`, title arm | same predicate. Share one helper with `follow_reach` so the mail and My feed cannot differ |
| `follow_last_activity`, title arm | beside `feed_visible()` |

`title_follow_film_ids` does not change, because the calendar reads it too. No entity branch, entity
page or person page changes, and neither does `synthesize`.

**Join time: `news.event_story.created_at`.** `timestamptz NOT NULL DEFAULT now()`, on the model and
in a migration. The migration adds the column nullable, fills it from `story.linked_at` (falling back
to `event.created_at`), then sets the default and `NOT NULL`. Adding it with the default first would
stamp every old row as joined today, and the next notify run would mail old cards. Writers do not set
it: the default covers the outgoing container during a deploy.

**Notify pass: `notify_service.py`.**

- A selector beside `deliverable_events(since)` for cards **newly reported** since then: a
  `FOLLOWER_ONLY_EVENT_TYPES` event whose earliest `event_story.created_at` is after `since`. It
  shares the published, slug, summary, type and region terms with `deliverable_events`; factor them
  out rather than copying them.
- `digest_event_ids` becomes: in the window and `follow_scope`, **or** newly reported and the title
  half of `follow_reach`.
- `events_considered` counts the distinct union of the two.
- The module docstring says the window is `created_at` only. Update it.

Notify runs after the daily chain, which rewrites the card's text from the story in the same run, so
the mail carries the outlet's version.

**Retraction link: `public/service.py`.** For the film page and for both sets of grouped-feed rows
(`_film_day_items`, `_entity_day_items`), `superseded_by` is null when the correcting event is not
`for_everyone()`. Resolve it in the query, as a correlated scalar subquery on an aliased `Event`, not
per row. `get_entity_events` keeps the raw value. Update the comments on the field in `public/dto.py`
and `frontend/src/api/types.ts`: null no longer always means "not superseded".

**Frontend.** No behaviour change. Either deploy order works (UX-6). Film pages are edge-cached, so
one can show the old list for up to an hour (ADR-0029).

**At deploy**, digest rows already queued for people who follow only the film lose their reach.
`load_lines` marks them `failed` with "no follow reaches the event any more", and the run still
succeeds. That is wanted, and needs no cleanup.

**Docs, written with this spec:** ADR-0019's amendment, and in `CONTEXT.md` the new term
**Follower-only** with changes to **Follow**, **Timeline**, **Last activity**, **Superseded** and
**Catalog-sourced event**. Ship them in the same PR.

## Acceptance criteria

| # | Criterion | Verified by |
|---|---|---|
| 1 | Each of the four types, with no story, is absent from `/feed/grouped`, `/feed` and `/films/{ref}`, and present under news with a story. A day holding only such cards is not a day, and `total` does not count it | `test_public_feed_grouped.py`, `test_public_feed.py`, `test_public_films.py` |
| 2 | On a film day with one such card and one release date, the row shows only the date, with `event_count` 1 | `test_public_feed_grouped.py` |
| 3 | `canceled`, `casting` and `crew_removed` with no story still show everywhere | same files |
| 4 | Someone who follows only the film gets no such card in My feed; someone who follows the studio, or the franchise, does, under that entity only; someone who follows both gets one line, under the entity | `test_timeline.py` |
| 5 | The same three people, in the notify pass and in the rendered digest | `test_notify_pass.py`, `test_digest_sender.py` |
| 6 | A story joining an old card queues it for the film's follower on the next run; a second story does not; someone already mailed it is not mailed again; someone who follows only the entity gets nothing new | `test_notify_pass.py` |
| 7 | A title follow's last activity ignores such a card, and a studio follow's does not | `test_follows.py` |
| 8 | The studio's and the franchise's pages list the card as before | `test_public_entity_events.py` |
| 9 | A film with only such cards is not in the sitemap, and one does not move another film's `lastmod` | `test_public_sitemap.py` |
| 10 | `superseded_by` is null on the film page and in both feeds when the correction is follower-only, and set when it is not. The entity page passes the raw value through, but lists only published cards, so it never shows a superseded one | `test_public_films.py`, `test_timeline.py`, `test_public_entity_events.py` |
| 11 | The migration fills old rows from `story.linked_at`, not from the migration's own time, and round-trips | `test_migrations.py` |
| 12 | In production the rule holds | the checks below |

Existing tests that expect one of these cards to reach a title follower or the main feed change to
match D-2. The studio and franchise tests should not need to change.

**Production checks, right after deploy:**

1. `GET https://api.backlotter.com/feed/grouped?limit=30`: no row with `news_backed: false` holds a
   `company_*` or `collection_*` event.
2. `GET /films/1413533-helldivers`: no `company_*` event in `tmdb_events`. It has six today.
3. `GET /films/1860809-the-woman-in-the-barn`: its trade-reported `company_attached` is still in
   `news_events`.
4. `GET /companies/5-columbia-pictures/events`: the Helldivers cards are still listed.
5. In a Python shell in the deployed backend container, for every user with a follow: no `title`
   pair from `follow_attribution_pairs` names a follower-only event. Also count `event_story` rows
   whose `created_at` differs from their story's `linked_at` and is at or after the deploy: only
   stories clustered since then.

Nothing here waits. Criterion 6 cannot be triggered by hand in production, because it needs a trade
to cover an old card, and that has happened 4 times in under three months. The integration test
stands in for it (UX-7). No validation ticket is needed.

## Out of scope

- Showing a swap as one line, or dropping one inside a group (NEU-3076).
- The new headings (NEU-3082). **For that ticket:** after this one, All updates, film pages and My
  feed's Films block never hold an unreported studio or franchise change, so "Studio and franchise
  changes" is a heading only for follower surfaces.
- The help text and the sentence under Follow (NEU-3086). The sentence stays true.
- Holding or dropping any card at the sweep. Every card is still created and summarized.

## Known limits

- **A late story changes a past day.** The card appears on All updates and in My feed under its
  original day, which most readers have already passed. Only the digest tells them.
- **Story cards about sales and distribution** also use `company_attached` and stay visible to
  everyone, because a trade reported them.
