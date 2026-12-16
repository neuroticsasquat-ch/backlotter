# NEU-3083 — Rumored and Planned films read In development

**Ticket:** NEU-3083 · **Story:** NEU-3090 · **Project spec:** `bl-ux-audit-fixes-project-spec.md`
(UX-1, UX-3 to UX-7 apply) · **Builds on:** NEU-3063 (the `canceled` stage) and NEU-3064 (the
opening), both merged · **Blocked by:** nothing · **ADRs:** 0002 (TMDB owns the status), 0029
(entity-page cache). None changes.

Written by `/personal:planit NEU-3083` on 2026-12-16, from an interview with Tom. Where this file
and the ticket differ, this file governs.

## Problem

`_STATUS_BASELINE` in `src/upmovies/public/arc.py` maps TMDB's `Rumored` and `Planned` to
`announced`, so a film nobody has announced reads as if a studio had.

**Evidence.** On 2026-12-16 the live pages for John Wick: Chapter 5 and Constantine 2 both marked
Announced as the current step. From the local catalog (last ingest run 2026-12-14):

| | Planned | Rumored |
|---|---|---|
| Films | 3,254 | 860 |
| With a news-backed `announced` update | 55 | 11 |
| With an opening ahead | 104 | 9 |

## Decisions

**D-1. `in_development` replaces `announced` as a film stage.** The steps are In development,
Shooting, Wrapped, Released. No film is ever in an Announced stage.

**D-2. Rumored and Planned share the stage and the label.** TMDB editors move films between the two
in both directions (127 Planned to Rumored, 49 back), so the difference says little.

**D-3. A missing or unknown status falls back to `in_development`.** It is the weakest stage, so it
claims the least. No film is in that state today.

**D-4. NEU-452 is kept, not amended.** TMDB data alone sets the stage, and news never does.

**D-5. `announced` stays as an event type.** Its "Announced" label, its place in the event ranking,
the cluster vocabulary and `ck_event_type` do not change. The moment a film becomes public is still
news here: it shows as an Announced update on the timeline, not as a step.

**D-6. The website reads a stage it does not know as the first step.** The label already falls back
this way; the stepper now agrees with it instead of marking no step.

The rest of NEU-3064's rule stands. `derive_arc_stage`, first match wins:

| Case | Stage |
|---|---|
| Status `Canceled` | `canceled` |
| Opening on or before today | `released` |
| Opening ahead, status `Released` | `wrapped` |
| `Rumored`, `Planned`, missing or unknown status | **`in_development`** |
| `In Production` / `Post Production` / `Released` | `shooting` / `wrapped` / `released` |

A film in development with an opening ahead keeps its "Opens …" line above the steps.

## Rejected

- **Announced when news reports it.** Only 66 of 4,114 films would qualify. Black Panther 3, Ghost
  Rider and Gremlins 3 would not, so the step would look arbitrary, and one wrong story could move
  a stage again (NEU-452).
- **Announced when a Planned film has an opening ahead.** TMDB data only, so it was allowed, but the
  "Opens …" line already says it.
- **A word or a step of its own for Rumored.** See D-2. "Rumored" is also the stored confidence on
  an update, which readers see as "unconfirmed".
- **No stage for an unknown status.** Every reader would need a missing-value case that no film uses.
- **Keeping the value `announced` and changing only its label.** The code would then say announced
  where the reader sees In development, beside an event type that really means announced.

## Implementation

One PR, backend and frontend together (UX-3). No migration, no setting, no change to stored data.

**Backend**

- `public/arc.py`:
  - Add `"in_development"` at the front of `ARC_STAGES`. Every rank moves up by one and their order
    does not change; unmapped event types stay below at -1. `announced` stays, as an event rank
    only, and a comment says so.
  - `_STATUS_BASELINE`: `Rumored` and `Planned` map to `in_development`.
  - `derive_arc_stage`: the fallback is `in_development`.
  - `_EVENT_STAGE` does not change. Nothing maps to `in_development`.
- `app/services/digest_sender.py`: in `ARC_STAGE_LABELS`, `"in_development": "In development"`
  replaces `announced`. `arc_stage_label` falls back to it. `DIGEST_BEAT_LABELS` does not change.

**Frontend**

- `api/types.ts`: in `ArcStage`, `"in_development"` replaces `"announced"`. The typecheck then finds
  every fixture to update.
- `components/film/labels.ts`: the same swap in `ARC_STAGES` and `ARC_STAGE_LABELS`, and
  `arcStageLabel` falls back to In development. `EVENT_TYPE_LABELS` does not change.
- `components/film/ArcStepper.tsx`: a `current` that is not a step counts as the first one (D-6).
  `canceled` never gets here, because `FilmHeader` shows its banner instead.
- Search rows and title parentheticals need nothing: they read `arcStageLabel`.
- Comments in `FilmHeader.tsx` and `labels.ts` that name "(Announced)" as the stage change too.

**Either deploy order works (UX-6).** A new website with the old API gets `announced`, which D-6 and
the label fallback both show as In development. An old website with the new API says "Announced" and
marks no step until it deploys, as NEU-3063 accepted.

**Docs.** `CONTEXT.md` gains **Film stage** (written with this spec).

## Acceptance criteria

| # | Criterion | Verified by |
|---|---|---|
| 1 | `Rumored`, `Planned`, `None` and an unknown status give `in_development`, with no opening and with one ahead. With an opening today or past they give `released` | `tests/unit/public/test_arc.py` |
| 2 | Event ranking is unchanged: `announced` still outranks `other` and loses to `casting` | the existing ranking tests in `test_arc.py`, unedited |
| 3 | The API returns `in_development` for a Rumored and for a Planned film on the film page and in search, and for an early film on entity pages and in the feed | `test_public_films.py`, `test_public_entity_pages.py`, `test_public_entity_events.py`, `test_public_person.py`, `test_public_feed_grouped.py` |
| 4 | A digest line for a Rumored and for a Planned film with no country, director or year reads "(In development)", and an unknown stage reads the same | `test_digest_ranking.py`, `test_film_parenthetical.py`, and `tests/integration/app/test_digest_sender.py`, starting from the TMDB status, beside the NEU-3064 test |
| 5 | The stepper shows exactly the four steps in order, marks the right one for each stage, and marks the first for a stage it does not know, `announced` included | `ArcStepper.test.tsx` |
| 6 | A search result with no release year reads "In development" | `useDebouncedSearch.test.ts` |
| 7 | An `announced` update still reads "Announced" on its card and in the digest | `labels.test.ts` and the digest's beat-label tests, unedited |
| 8 | The live site shows it | the check below |

**Check on the live site, right after both deploys.** Nothing here waits for a scheduled run.

1. `/film/1457759-john-wick-chapter-5` (Rumored): In development is the current step.
2. `/film/1865412-constantine-2` (Planned): the same.
3. Search for "John Wick: Chapter 5": the result reads "In development".

A new build starts with an empty page cache, because the cache key holds the build's commit
(ADR-0029). If TMDB has moved one of these films on by then, take another with the same status. The
digest is covered by criterion 4, so nobody waits for a mail. No validation ticket is needed.

## Out of scope

- Canceled (NEU-3063) and Released (NEU-3064).
- A film TMDB still lists as Planned although news says it is shooting. 18 films are like this. They
  read In development until TMDB changes, which is NEU-452's decision.
- The wording of updates about a status change, such as "The film is now listed as rumored."
