# NEU-3078 — A cast member who only moves in the billing is not news

**Ticket:** [NEU-3078](https://linear.app/neuroticsasquatch/issue/NEU-3078) · milestone M5 — Less noise, more choice · story NEU-3097
**Project spec:** `bl-ux-audit-fixes-project-spec.md` (UX-4, UX-6 and UX-7 apply)
**Planned:** 2026-12-16, against `main` @ db9919c
**Data:** the local mirror of production, credit changes from 2026-08-12 to 2026-12-14 (124 days)

The ticket was filed as "Hold credit changes longer on films whose credits keep flipping". Planning
measured that rule and rejected it (§2). The same measurement found the real cause of a third of the
"reversals", and this spec fixes that instead.

## 1. Problem

The credit history records a cast credit only while the person is in the top five billed, because
that is **seed grade**. So the log writes `removed` when somebody slips from fifth to sixth, and
`added` when somebody rises from sixth to fifth. The sweep publishes both as news:

- "X is no longer listed in the cast." X is still in the cast.
- "X is now listed in the cast." X was in the cast all along.

One real change often causes the other kind: when a new name enters at third, the fifth-billed actor
"leaves"; when the second-billed actor leaves, the sixth "joins".

`test_a_cast_member_falling_out_of_the_top_five_is_recorded` left "whether such a pair should ever
card" to NEU-1083, which never answered it.

| Published updates (catalog-sourced) | Total | Only false names | Some false names |
|---|---|---|---|
| Cast departures (`cast_removed`) | 205 | 83 | 2 |
| Castings (`casting`), no story attached | 1,586 | 234 | 38 |

- 101 of the 287 names on departure updates never left. Examples: Jason Schwartzman and Jake Johnson
  on Spider-Man: Beyond the Spider-Verse.
- Those 83 departures wrongly marked 67 casting updates as superseded, of 136 superseded in all.
- 383 of 3,144 cast additions whose person is still credited were rises by somebody in the cast
  before we first saw the film. **All 383** landed in the same observation as a removal from the
  top five, which is what a billing move looks like.

## 2. Why there is no longer hold

`scripts/analyze_credit_survival.py` was rerun on this data, and the proposed rule was replayed
against the sweep passes that really ran. A film has the signal when one of its credits was added
then removed, or removed then added, within the last 30 days. The signal is read at each pass.

Under today's 72-hour hold, 4,016 additions published and 277 (6.9%) were later removed.

| Rule | Reversals stopped | Sound additions delayed |
|---|---|---|
| 1 flip in 30 days, hold 120h (the most the boot check allows at a 7-day lookback) | 9 (3%) | 413 |
| 1 flip in 30 days, hold 168h, lookback 9 days | 18 (6%) | 413 |
| 1 flip in 30 days, hold 336h, lookback 16 days | 34 (12%) | 413 |
| 1 flip in 30 days, hold 720h, lookback 32 days | 51 (18%) | 413 |
| 2 flips in 30 days, hold 336h | 24 (9%) | 200 |
| 3 flips in 90 days, hold 336h | 23 (8%) | 136 |
| Everybody held 120h | 40 (14%) | 3,739 |

- **The signal is usually absent.** Only 70 of the 277 reversals were on a film with any flip in the
  60 days before publication. That is the ceiling for every rule of this kind, whatever the hold.
- **The tail is long.** 72% of removals come more than 96 hours after the addition. In the summer
  study it was 34%, because only 20 days of history could be seen.
- **92 of the 277 are billing slips**, which no hold can stop: the person never leaves.
- Without the slips, 185 of 3,923 additions (4.7%) were reversed, and the 120h rule stops 8 of them.

NEU-1372's "57% of reverts are on a film that had already flapped" still holds (52% now). It counted
reverts that the 72-hour hold already stops.

**Rejected with it:** a wider `SWEEP_EVENT_LOOKBACK_DAYS`, a second hold setting, and the same signal
for company changes.

## 3. Decisions

**D-3078.1 — The change log keeps every crossing.** `film_credit_change` goes on recording slips and
rises. `link/premodel.py` (`credits_at`) rebuilds a film's seed-grade credits at a past date from it.
The rules below decide what is published, not what is recorded. The existing test stays, with its
comment updated to name this decision.

**D-3078.2 — A departure publishes only if the person is out of the cast.** `_card_detachment_group`
drops a name whose person still has any cast credit on the film in `catalog.film_credit`, at any
billing. This is the live-state check `quarantine_company_changes` already makes for studios. Crew
removals don't change, since crew has no billing.

**D-3078.3 — An exit from below fifth is recorded.** Today a person who slips to eighth and then
leaves writes no second row, so with D-3078.2 alone the real departure would never publish.

- In `_upsert_credits`, when a stored cast credit is gone from the incoming cast entirely, was not
  recorded grade, and the film's log already holds a cast row for that person, write a `removed` row.
- A first observation stays a baseline and writes nothing.
- Somebody with no row in the log still leaves silently. Nothing was published about them.
- `credits_at` then reads such a person as present until the exit. That is true of the cast, though
  not of the top five. Accepted.

**D-3078.4 — One departure, dated by the exit, after the full dwell.** Two gates change in
`_card_detachment_group`:

- A `removed` row is skipped when a later `removed` row exists for the same person and role on the
  film. Otherwise a slip five days old would publish a vandal's deletion the same morning, past the
  3-day dwell.
- `_has_prior_attachment_card` becomes "the person's latest card of this pair before the removal is
  an attachment". Otherwise a person who left, returned at eighth and left again would get two
  departures with no joining between.

**D-3078.5 — A rise is news only if the person joined since we first saw the film.** The test goes
in `_uncarded_attachments`, for `cast` only. A person is dropped when all of these hold:

- they have no earlier card of this pair on the film;
- the row is not an admission row (`changed_at` differs from `film.credits_observed_at`), because
  EF-4 publishes a followed person's existing credit on purpose;
- their cast credit was created more than 48 hours before `film.credits_observed_at`.

So somebody added at twelfth last week and moved to second today is announced (about 135 such people
in the 124 days). Somebody who was sixth when we first saw the film is not. Somebody whose departure
we published is announced when they return, so the latest card still matches the film.

**D-3078.6 — A credit's creation date is read from its id.** TMDB's `credit_id` is a 24-digit hex
id whose first eight digits are the creation time in Unix seconds. All ids in the mirror have that
form, and the 383 of 383 result in §1 confirms the reading. One pure function in `catalog/` returns
the time, or `None` for an id of another form.

- `None` counts as new, which is today's behavior.
- A person with several cast credits on a film is dated by the oldest.
- TMDB sometimes reissues an id. The rise then looks new and publishes, as today.
- The 48 hours absorb TMDB's caching. Of 105 credits created in the two days before our first look,
  only 28 arrived with a removal, so most are real additions.

**Rejected:** a column on `film_credit_change` marking billing moves. It needs a migration, covers no
past row, and cannot tell a late joiner from somebody we saw on the first day.

**D-3078.7 — No new setting, no migration, no new count on the sweep's detail line.** A dropped name
is a skipped group, as a suppressed name is today.

**D-3078.8 — Old updates are corrected once**, by `scripts/prune_billing_move_cards.py`. It follows
`prune_admission_cards.py`: dry by default, `--apply` to write, with an audit printed first that
includes the notifications each update earned. In this order:

1. **Departures.** A name on a catalog `cast_removed` card is false when the person's current cast
   credit on the film was created before the card's `occurred_at`. (A person who left and came back
   has a newer credit, so their departure stands: 18 names.)
   - Every name false: set the cards it superseded back to `published` with `superseded_by` NULL,
     then delete it. Restore first, because the foreign key only clears the link, not the status.
   - Some names false: take them off `subject_key`, render the summary again with the live template,
     and restore a superseded card only if it names nobody who did leave.
2. **Castings.** A name on a catalog `casting` card is false under D-3078.5's test. Delete or trim on
   the same terms, and date a trimmed card by the names that remain. A trimmed card whose new date
   collides with another under `uq_event_catalog_change` keeps its date.
   - Skip any card with a story attached (4 today).
3. **Change rows stay** (D-3078.1). The deployed sweep will not publish them again.

Selection uses the same functions as the sweep, so the script and the rule cannot drift apart.

## 4. Glossary

`CONTEXT.md` gains **Billing move** with this spec. The implementing PR updates the entries its code
makes untrue: **Credit attachment event** (a rise), **Credit detachment event** (still in the cast,
and the latest-card gate), and **Recorded grade** (the exit row of D-3078.3).

## 5. Acceptance criteria, and how each is checked

| Criterion | Check |
|---|---|
| Fifth to sixth publishes nothing, on every pass until the row ages out | Integration test, `tests/integration/ingest/sweep/test_credit_events.py` |
| Slip, then exit from below fifth, publishes one departure dated by the exit, after the 3-day dwell | Same file |
| Left, returned at eighth, left again: one departure | Same file |
| A person leaving the cast from the top five publishes as before | Existing tests |
| Sixth to fifth, in the cast at first sight: nothing | Same file |
| Added at twelfth after first sight, then second: one casting | Same file |
| A followed person's admission row still publishes | Same file |
| A published departure followed by a return with the old credit id publishes a casting | Same file |
| The log still records a slip and a rise; an exit from below fifth writes a row only for somebody in the log; a first observation writes none | `tests/integration/ingest/tmdb/test_credit_history.py` |
| The id reader: a known id, a malformed one, several credits | Unit test |
| The script deletes, trims, restores, skips a card with a story, and finds nothing on a second run | `tests/integration/scripts/test_prune_billing_move_cards.py` |

**After deploy, in one sitting:**

1. Confirm the worker runs the new image. It deploys apart from the API, and an old sweep would
   publish again what the script deletes.
2. Dry run of the script in the deployed container. Expect about 85 departures and 272 castings, plus
   any from the sweeps since 2026-12-14.
3. Run it with `--apply`.
4. Second dry run: nothing to correct.
5. The Spider-Man: Beyond the Spider-Verse page shows no departure for Jason Schwartzman or Jake
   Johnson. Entity pages are cached for an hour, so read the API's answer if the page is old.

Nothing here waits for a sweep. Waiting would only show that no slip happened that day. The
integration tests prove the rule, and the script's second dry run tests the property itself: no
published update names somebody who only moved. Run it again at any time.

## 6. Out of scope

- Any change to `SWEEP_CREDIT_QUARANTINE_HOURS`, `SWEEP_CREDIT_DWELL_DAYS` or the lookback. The boot
  check does not change.
- The top-five cut itself (NEU-1090).
- The 4.7% of additions that really are reversed. On this data no signal from a film's history
  catches enough of them.
- Company changes. They already check live state, and NEU-3076 handles swaps.
- Story-sourced casting updates, and the stamp that links a story to a change row.
- Digests already sent.

No check here is slow, so there is no validation ticket.

## 7. Reproducing the counts

False names on departures; the castings query has the same shape, with D-3078.5's test:

```sql
select count(distinct e.id) cards, count(*) names,
       count(*) filter (where j.joined < e.occurred_at) never_left
from news.event e
cross join lateral unnest(e.subject_key) n(name)
join catalog.film_credit_change r
  on r.film_id = e.film_id and r.change = 'removed' and r.credit_type = 'cast'
 and r.changed_at = e.occurred_at
join catalog.person p
  on p.id = r.person_id
 and lower(regexp_replace(p.name, '[^[:alnum:]]', '', 'g'))
   = lower(regexp_replace(n.name, '[^[:alnum:]]', '', 'g'))
cross join lateral (
  select min(to_timestamp(('x' || lpad(substr(x.credit_id, 1, 8), 16, '0'))::bit(64)::bigint)) joined
  from catalog.film_credit x
  where x.film_id = e.film_id and x.person_id = r.person_id and x.credit_type = 'cast') j
where e.event_type = 'cast_removed' and e.provenance = 'catalog';
```
