# NEU-3077 — Hold "Shooting has started" for 72 hours

**Ticket:** NEU-3077 · **Story:** NEU-3097 · **Project spec:** `bl-ux-audit-fixes-project-spec.md`
(UX-4 and UX-7 apply) · **Blocked by:** nothing · **Changes:** EF-6 of
`bl-entity-follows-project-spec.md` and the 2026-08-11 refinement of ADR-0014, both already amended
beside this file. ADR-0002 and ADR-0017 stand.

Written by `/personal:planit NEU-3077` on 2026-12-16, from an interview with Tom. Where this file
and the ticket differ, this file governs. It adds one thing the ticket lacks: backward moves (D-3).

## Problem

The sweep publishes "Shooting has started." the first time it sees a film move to `In Production`.
Two kinds of move make that false.

**Evidence**, from the local copy of production data (status changes from 2026-07-05 to 2026-12-14,
366 moves to `In Production`):

| Moved from | Moves | Back to Planned or Rumored within 72 h | within 96 h | within 14 days |
|---|---|---|---|---|
| Planned | 238 | 7 | 9 | 16 |
| Rumored | 38 | 8 | 9 | 13 |
| Post Production | 55 | 1 | 2 | 2 |
| Released | 35 | 0 | 0 | 0 |

- **Undone moves.** Of the 276 moves from Planned or Rumored, 29 were undone within 14 days. These
  are the ticket's figures.
- **Backward moves.** 90 moves came from `Post Production` or `Released`. TMDB was correcting a
  status, and no shooting started. They produced 86 of the 335 "Shooting has started" updates (26%)
  that can be traced to a move. The ticket did not count them.

## Decisions

**D-1. A move to `In Production` waits out the existing quarantine.** It publishes on the first
sweep at least `SWEEP_CREDIT_QUARANTINE_HOURS` (72) after TMDB's change was recorded, and only if
the move still stands. Sweeps are daily, so the real wait is usually up to 96 hours. At that length
the hold stops 18 of the 29 undone moves.

**D-2. A move stands only while it is the film's latest status change.** Any later status change
ends it, and it publishes nothing:

| Later change | Result |
|---|---|
| Back to Planned or Rumored | Nothing. It was undone |
| On to Post Production | Nothing for the start. The wrap update has already published. "Shooting has started" would appear days after "Shooting has wrapped" |
| On to Released or Canceled | Nothing for the start. A cancellation publishes as it does today |
| Back to Planned, then In Production again | The first move is dead. The second starts its own 72 hours |

**D-3. A move from `Post Production` or `Released` never publishes "Shooting has started".** This is
a rule about what the change means, so it applies whatever the hold is set to. A move from any other
status, including `Canceled` or none, can publish.

**D-4. Reuse `SWEEP_CREDIT_QUARANTINE_HOURS`.** One length covers everything that waits. There is no
new setting, compose line or Coolify value, and `validate_sweep_configuration` already refuses a
hold too long for `SWEEP_EVENT_LOOKBACK_DAYS`. `0` turns D-1 and D-2 off together, as it does for
credits, studios and franchises.

**D-5. Nothing else about the update changes.** It stays `confirmed`, once per film, and dated
(`occurred_at`) when TMDB moved, with the same text, so `TEMPLATE_VERSION` stays. The feeds list it
on the day it publishes (ADR-0016). Wraps and cancellations still publish on the next sweep.

**D-6. A trade story is never held.** A story reporting the start during the hold publishes at once
through the link and cluster stages. When the hold ends, `_already_carded` finds that update and the
sweep adds nothing. This works today and gets a test.

**D-7. The film's stage is not held.** The film page reads Shooting as soon as TMDB says so, up to
four days before the update appears (ADR-0017: state is never held, events are).

### Rejected

- **Holding every status change.** Wraps and cancellations are rarely undone (7 of 704, and 0 of
  91), and the wait would cost readers timely news.
- **Publishing the start after the film has wrapped**, or publishing both together. Since July, one
  film that moved from Planned or Rumored wrapped within 96 hours. That does not justify updates in
  the wrong order or a second release path.
- **A separate setting.** It would need its own boot check and a value in two Coolify resources, and
  nothing yet asks for a different length.
- **Checking `film.status` instead of later changes.** It misses Planned → In Production → Planned →
  In Production: the status matches again, so the first move would publish although the film has been
  in production for less than 72 hours.

## Build

`src/upmovies/ingest/sweep/field_events.py`:

- **`classify_field_change`** returns `None` for a move to `In Production` whose `old_value` is
  `Post Production` or `Released` (D-3).
- **A new pure function** splits the backlog into eligible and held, shaped like
  `quarantine_collection_changes` but with no session. It holds only rows that classify as
  `production_start`, and passes every other row through. A start is eligible when
  `changed_at + hold <= now` and no later status row for the same film is in the backlog. "Later"
  is the loader's order, `(changed_at, id)`.
  The backlog is enough to decide this. The trigger records every status change, any change later
  than a row in the window is also in the window, and status rows are never stamped with
  `carded_by_event_id`, so the loader skips none.
- **`run_field_change_events`** takes `quarantine_hours: int = 0`, defaulting to off like the other
  phases, and applies the split before its loop.
- **`FieldEventResult.held`** counts withheld starts, both waiting and no longer standing, as the
  other phases do. `changes_read` stays the whole backlog.

Elsewhere:

- `pipeline_run.py` passes `settings.sweep_credit_quarantine_hours`.
- `summary.py`: the clause becomes `events: 4 carded from 31 changes, 27 already carded, 2 held, 1
  failed`. Its docstring says why the count is there.

No migration, no frontend change, no backfill. Updates already published stay.

**Text that becomes untrue, changed in the same PR:**

| Where | Change |
|---|---|
| `field_events.py` docstring | "Confidence is `confirmed`" keeps its first half. A status is still TMDB's own field, and wraps and cancellations are still not held. A start is, because TMDB often takes it back |
| `field_events.py`, the `TRACKED_FIELDS` comment | It contrasts franchise changes with status by the quarantine. Starts now wait too |
| `catalog_events.py`, the `STATUS_EVENT_TYPES` comment | "no quarantine (a scalar field …)" is now true of wraps and cancellations only |
| `config.py` and both compose files, `SWEEP_CREDIT_QUARANTINE_HOURS` | Say it also holds production starts |
| `configuration.py` docstring and its two messages | "Only the attachment quarantine", "Held attachments would age out": held starts would too |
| `AGENTS.md`, the quarantine gotcha | Same |

`CONTEXT.md` (**Quarantine**, **Catalog-sourced event**), ADR-0014 and EF-6 are already updated
beside this file and ship in the same PR.

## Acceptance criteria

| # | Criterion | Verified by |
|---|---|---|
| 1 | A start less than 72 hours old publishes nothing and counts as held | integration test |
| 2 | A start that stands publishes once, on the first pass at or after 72 hours, dated when TMDB moved. A second pass adds nothing | integration test, with a pass before and two after |
| 3 | A start undone within the hold publishes nothing, on every later pass in the window | integration test |
| 4 | A film that reaches Post Production within the hold publishes the wrap at once and never the start | integration test |
| 5 | In Production → Planned → In Production publishes only from the second move, 72 hours after it | unit test of the split |
| 6 | A move from Post Production or Released publishes nothing, with the hold on and at `0` | unit test of `classify_field_change`, one integration test |
| 7 | A cancellation and a wrap made yesterday publish on the next sweep with the hold at 72 | integration test |
| 8 | A start already reported by a trade story adds no second update when its hold ends | integration test |
| 9 | With the hold at `0`, a start publishes at once | the existing tests, which pass no hold |
| 10 | The sweep passes the configured hours to this phase, and its detail line shows the held count | a test beside `test_sweep_threads_quarantine_hours`, and `test_summary.py` |
| 11 | On production, the hold sorts real changes as this spec says | the preview below |

Tests go in `tests/unit/ingest/sweep/test_field_events.py`, `test_summary.py`,
`tests/integration/ingest/sweep/test_field_events.py` and `tests/integration/test_pipeline_run.py`.

### The production check (criterion 11)

Once the worker has deployed, run the new function over the last 7 days of production status changes
in the deployed worker container, read-only: `load_change_backlog`, then `classify_field_change` and
the split, printing each move to `In Production` with its film, its previous status and one of
`held`, `no longer standing`, `backward` or `ready`. The ticket is done when every row's label
matches its dates and the film's later changes. About 16 moves a week means there is always a
sample. It writes nothing and takes a minute.

It replaces waiting for the 07:30 UTC sweep, and it replaces starting a sweep by hand, which is a
long catalog pass that also publishes whatever else is ready. The worker refuses a deploy while a
job is running, so check that it deployed first.

## Out of scope

- Holding wraps, cancellations or release dates.
- Withdrawing a start that is undone after it publishes: 11 of the 29 in five months.
- Backward moves into `Post Production`, such as Released → Post Production. Not measured here.
- Correcting false updates already published. They age off the feed.
- A longer hold for films whose credits keep flipping (NEU-3078).

No check here is slow, so there is no validation ticket.
