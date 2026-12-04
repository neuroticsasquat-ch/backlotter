# Replaying a `joining` field on casting mentions — 2026-12-03

> NEU-2778. NEU-2744 scored a re-route check that sends an attach to a casting event to the
> create branch when the group's casting-beat mentions name someone the film has not carded.
> It found later signings, but it also re-routed follow-up coverage that names people who did
> not join (`2026-12-03-neu-2744-casting-reroute.md`). This replay adds a `joining` field to
> the person mentions contract, `true` when the story reports that person newly joining the
> film on a casting beat. It then scores the same check reading only `joining: true` names.
>
> The 95 NEU-2741 decisions (92 distinct calls) were sent three times under the prompt with
> the field (`new`), and only that wording, to the production pair (`deepinfra`,
> `deepseek-ai/DeepSeek-V4-Pro`). That was 285 calls for $0.78. The payloads are Section E of
> `2026-12-03-neu-2741-queries.sql`, run against the local prod-refreshed copy (last ingest run
> 2026-11-13 23:00 UTC), as for NEU-2743. They are not committed, as they were not there.
>
> - Replies: `2026-12-03-neu-2778-replies.jsonl.gz`.
> - Grouping outcome per decision: `2026-12-03-neu-2778-replay.csv`
>   (`replay_cluster_casting_rule.py --candidate joining --wordings new --repeats 3`).
> - The check's verdict per decision: `2026-12-03-neu-2778-reroute.csv`
>   (`score_cluster_casting_reroute.py --wording new --joining --stage ...`).
> - Each decision's film status and release date on the day, for the check's stale-stage skip:
>   `2026-12-03-neu-2778-film-stage.sql`, output committed as `...-film-stage.jsonl`.
>
> The baseline for "today's prompt" is the `old` wording in NEU-2743's replies. The scorer
> reproduces NEU-2744's numbers on them exactly.

## Outcome

**The check clears every threshold, so it ships.** `apply_cluster_decisions` re-routes as
NEU-2744 specified, reading only `joining: true` names. `CLUSTER_PROMPT_VERSION` is 4.

| Set (right answer, from `...-neu-2741-decisions.csv`) | Calls | Re-routed, runs 1 / 2 / 3 | NEU-2744, every name | Threshold |
|---|---|---|---|---|
| over-merge, later signing (re-route) | 37 | **31 / 31 / 32** | 37 / 28 / 25 | at least 30 in every run |
| over-merge, not a signing (keep) | 2 | 0 / 0 / 0 | 0 / 0 / 0 | — |
| continuation (keep) | 24 | **2 / 1 / 1** | 7 / 5 / 8 | at most 2 in any run |
| new-event (an attach re-routed is a wrong attach recovered) | 32 | 19 / 21 / 23 | 16 / 17 / 16 | — |

| Mention yield: over-merge attaches whose placed stories carry a casting-beat mention | Run 1 | Run 2 | Run 3 | All |
|---|---|---|---|---|
| Today's prompt (NEU-2743 `old`), Acting or unstated | 37 / 38 | 29 / 33 | 26 / 32 | 92 / 103 (89%) |
| Today's prompt, Acting only | 37 / 38 | 25 / 33 | 22 / 32 | 84 / 103 (82%) |
| With `joining`, Acting or unstated | 35 / 35 | 35 / 35 | 37 / 37 | 107 / 107 |
| With `joining`, Acting only | 35 / 35 | 35 / 35 | 37 / 37 | 107 / 107 |

The later-signing margin is thin, and it is thin because of the skip described in
[The stale-stage skip](#the-stale-stage-skip). Without it the check re-routes 34, 35 and 36.

The ticket's baseline was 148 of 166 (89%), both NEU-2743 rules, Acting only. On the
Acting-only count above, those replies give 146 of 166. NEU-2743's note does not say how it
counted, and the difference does not change the result. Yield did not fall on any definition. Asking for
`joining` made the model list the casting beat's people more consistently, not less.

## The later signings not re-routed

| Call | Runs | Why |
|---|---|---|
| *Bad Influence* 10-30 | 1, 2, 3 | stale-stage skip: the film was in Post Production |
| *Iron Jane* 10-23 | 1, 2, 3 | stale-stage skip: Post Production |
| *Lincoln in the Bardo* 09-04 | 1, 2, 3 | stale-stage skip: Post Production |
| *Scapegoat* 09-26 | 2, 3 | stale-stage skip: TMDB's release date was 2024-08-16 |
| *Scapegoat* 09-26 | 1 | the model formed a new casting event itself |
| *Naughty* 10-23 | 1 | the model formed a new casting event itself (right) |
| *Throttled* 10-30 | 1 | the model formed a new casting event itself (right) |
| *Egg Baby* 10-22 | 2 | the model formed a new casting event itself (right) |
| *Pumping Black* 10-15 | 2 | the reply left the stories out of every group (`missing`) |
| *Pumping Black* 10-15 | 3 | the reply formed a new `production_start` event |

Apart from the skip, no attach to a casting event that the check judged was a miss. Wherever
the model attached a later signing, the stories marked somebody unrecorded as joining.

## The continuation calls re-routed

| Call | Runs | Triggered by | What the story is |
|---|---|---|---|
| *Tangled* 08-17 | 1, 2, 3 | "King Frederic" (run 1); "King Frederic", "Queen Arianna" (runs 2, 3) | "Tangled Live-Action Adds Major Royalty To The Remake's Cast". The summary names the two roles and neither actor, so the model wrote the character names in `name_as_written`, marked `joining: true`. |
| *Gods Don't Give Gifts* 11-06 | 1 | "Claire Boucher" | Grimes's cameo. The card records her as `grimes`; the story gives her legal name. Run 1 marked both names joining. |

*Tangled* is new. NEU-2744's leaks did not include it, and it is a mention defect, not a
judgement one: a role written where a name belongs. *Gods Don't Give Gifts* is the alias case
NEU-2744 found, which this ticket left out of scope.

Every other NEU-2744 leak is kept in every run: *Days of Thunder 2* (Tom Cruise, Randy Quaid),
*The Princess Diaries 3* (Anne Hathaway), *Bad Fairies* (Cynthia Erivo), *Boutique* (Paul
Giamatti), *The Hunt for Gollum* (Viggo Mortensen), *Pawn Shop* (Gilbert Trejo). The
over-merge pair separates as it should: *Playmates* 10-07, Jessica Biel joining, re-routes in
every run; *Playmates* 10-09, Biel asked to reconsider, is kept in every run.

## The grouping half moved

`joining` changes extraction, but the replies' grouping differed from NEU-2743's `old` runs
(`...-neu-2778-replay.csv` against `...-neu-2743-replay.csv`):

| Set | Today's prompt, right, runs 1 / 2 / 3 | With `joining` |
|---|---|---|
| over-merge, later signing (a new casting event) | 0 / 1 / 1 | 3 / 1 / 0 |
| new-event (a new event) | 15 / 13 / 11 | 8 / 9 / 7 |
| continuation (attach) | 17 / 14 / 16 | 20 / 20 / 19 |

The model attached more of the new-event calls and dropped fewer continuation stories. The check
covers the first: it re-routed 19, 21 and 23 of the new-event attaches. Counting the model's own
new casting events, the new-event calls end as a new event 29, 31 and 31 times out of 32,
against 32, 30 and 28 for NEU-2744's check on today's prompt. The replay's non-determinism
(NEU-2743 → *The replay does not reproduce production*) is large enough that these shifts are
not attributed to the field.

One continuation call, *Better Than the Movies* 09-30 in run 3, came back from the model itself
as a new casting group. That is grouping, outside the check, and the create branch's cast
comparison decides it as before.

## What shipped

- **The prompt.** The person contract gains the `joining` bullet and the field in its output
  shape, byte for byte the text replayed here (`_JOINING_FIELD` in the replay script).
  `CLUSTER_PROMPT_VERSION` is 4: a casting mention stamped 3 or earlier says nothing about
  joining.
- **The parse and the row.** `parse_cluster_mentions` keeps `joining` only as a JSON boolean.
  `story_person.features` carries it beside `title_mentioned` and `event_type`. It is jsonb, so
  there is no migration.
- **The check.** `joining_names` takes the group's casting-beat mentions (Acting or unstated)
  marked `joining: true`, normalised, less `recorded_subject_names`. When a group attaches to a
  casting event and a name is left, the group goes to the create branch as a `casting` group
  with those names as `cast` and the target's confidence. The decision line reads `llm=attach`,
  `note=attach-rerouted:new-cast`. It is skipped on a film whose casting beats are stale (below).
  ADR-0004 carries a dated note on the narrowing.

## The stale-stage skip

The check skips a film whose casting beats are stale on the day (`is_stale_stage`: status Post
Production or Released, or a release date already past). There the create branch rejects a
new casting group as `stale-stage:casting`, while an attach is deliberately ungated
(`test_apply_does_not_gate_attach_to_existing`). Without the skip, a re-route there would not
form a card. It would turn a story the attach kept into a dropped one.

Four later signings are on such films, read from `catalog.film_field_change` as of the call:
*Bad Influence*, *Iron Jane* and *Lincoln in the Bardo* were in Post Production, and
*Scapegoat*'s TMDB release date was 2024-08-16. For them the check keeps today's behaviour, and
the over-merge stands. That costs three or four later signings a run. A fix belongs to the
stale-stage rule (a casting beat announced after wrap is not necessarily old news), which this
ticket does not change.

## What next

- **Character names as people.** *Tangled* shows a casting story that names only roles can
  come back with the role in `name_as_written` and `joining: true`. In production that opens a
  casting card keyed `king frederic`. It happened on one call in 24 here. Watch for
  `attach-rerouted:new-cast` lines whose card names a role. If it recurs, the fix is in the
  extraction contract ("a role is never a name"), not in the check.
- **Name aliases in `subject_key`** (Grimes) stay out of scope, as the ticket set.
- **Later signings on a wrapped film** keep over-merging (the skip above). Whether a casting
  beat after wrap is stale is the stale-stage rule's question, not this check's.
- **The 27 over-merged events stay as they are.** Repair was out of scope here too.

## What this note does not cover

- **Production behaviour.** The replay does not reproduce production exactly (NEU-2743's note
  says why), and production's mentions before today carry no `joining`, so they cannot be
  scored this way. The decision lines are the measure from here.
- **Per-call reading of the kept continuation calls.** The 22 or 23 continuation calls kept per
  run were not each read, beyond the NEU-2744 leaks named above.
