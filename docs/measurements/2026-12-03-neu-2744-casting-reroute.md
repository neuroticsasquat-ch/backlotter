# Scoring the casting re-route check offline — 2026-12-03

> NEU-2744. It scores the fallback that `2026-12-03-neu-2743-casting-rule-replay.md` →
> *What next* designed, before any of it is built. Today an attach to a casting event is
> accepted whatever the story reports. The proposed check, in `apply_cluster_decisions`: when a
> group attaches to an existing casting event, take its stories' casting-beat mentions
> (`event_type: casting`, department Acting or unstated), normalise them with `normalize_name`,
> and subtract the film's recorded casting names (`recorded_subject_names`). If a name is left,
> send the reply's group to the create branch, as if the model had asked for a new casting
> event.
>
> It is scored two ways on the 95 NEU-2741 decisions. The first uses the `old` replies in
> `2026-12-03-neu-2743-replies.jsonl.gz`, NEU-2743's three runs of today's prompt on the
> production pair, as the ticket asks. The second uses the mentions production itself wrote to
> `news.story_person` for the same stories on the day. No model was called.
>
> The script is `scripts/score_cluster_casting_reroute.py`. It holds the check itself, because
> the check never reached `cluster.py`. Per-decision recorded cast, TMDB cast and production
> mentions come from `2026-12-03-neu-2744-decision-cast.sql` (output committed as
> `...-decision-cast.jsonl`). The replies are scored against the payloads Section E of
> `2026-12-03-neu-2741-queries.sql` prints, as the NEU-2743 replay was; those are not committed,
> as they were not there. Per-decision verdicts are in `2026-12-03-neu-2744-reroute.csv`
> (replies, 285 rows, `run` 1 to 3) and `...-reroute-production.csv` (95 rows, `run` 0).

## Outcome

**The check does not clear the thresholds, so `apply_cluster_decisions` is unchanged.** It
finds later signings well. On every reply where the model attached one and named anybody, it
re-routes it. But it also re-routes follow-up coverage of a beat already on the card, at
two to four times the rate the ticket allows:

| Set (right answer, from `...-neu-2741-decisions.csv`) | Calls | Replies, runs 1 / 2 / 3 | Production mentions | Threshold |
|---|---|---|---|---|
| over-merge, later signing (re-route) | 37 | **37 / 28 / 25** | 28 | at least 30 in every run |
| over-merge, not a signing (keep) | 2 | 0 / 0 / 0 | 1 | — |
| continuation (keep) | 24 | **7 / 5 / 8** re-routed | 7 re-routed | at most 2 in any run |

The later-signing threshold fails in runs 2 and 3, and the continuation threshold fails in
every run and on production's mentions. By the ticket's rule this ends with this note and no
code change: no unit tests, and no note on ADR-0004, which this would have narrowed.

The two thresholds fail for different reasons. The first fails because of the replay. The
second fails because of the check itself.

## The later signings: the misses carry no mentions

The check cannot see a story the reply names nobody in. **Every later-signing miss, in every
run and on production's mentions, is a decision whose placed stories have no casting-beat
mention, or that the reply did not attach at all**, with one exception. Every miss, by run. Run 1
has none. "No mention" is an attach to the casting event whose placed stories carry no
casting-beat mention. `missing` is a reply that put the stories in no group, the replay defect
the NEU-2743 note describes:

| Call | Run 2 | Run 3 | Production |
|---|---|---|---|
| *Compassionate Release* 11-10 | | missing | |
| *Copperhead* 09-15 | | | no mention |
| *Deadlocked* 09-01 | | missing | no mention |
| *Iron Jane* 10-23 | no mention | missing | |
| *Lincoln in the Bardo* 09-04 | | | no mention |
| *Lizard Music* 10-16 | new casting event (right) | | |
| *Love Love* 08-27 | | | no mention |
| *Narcs* 10-14 | | no mention | |
| *Naughty* 10-09 | | names only Jennifer Aniston, on the card | |
| *Naughty* 10-22 | no mention | missing | |
| *Naughty* 10-23 | | no mention | |
| *Old Friends New Friends* 09-12 | missing | | no mention |
| *Old Friends New Friends* 10-02 | missing | | |
| *PREPPY* 10-16 | | no mention | |
| *PREPPY* 10-24 | | missing | |
| *Pumping Black* 10-15 | new `production_start` event | | |
| *Seasons* 08-21 | | | no mention |
| *Seasons* 08-28 | | | no mention |
| *Seasons* 09-02 | missing | | no mention |
| *Supermax* 09-02 | | | no mention |
| *Survive: The Game* 11-05 | no mention | | |
| *The Decline of F\*cking Western Civilization* 10-17 | no mention | no mention | |
| *Throttled* 10-30 | | new casting event (right) | |
| *Untitled Fred Astaire Biopic* 10-02 | | no mention | |

Two of these, *Lizard Music* 10-16 in run 2 and *Throttled* 10-30 in run 3, are right answers:
the model formed the new casting event itself, and the check had nothing to do. *Naughty* 10-09
is the one miss the check saw and judged wrong.

Of the attaches that did name somebody, the check re-routed all of them in runs 1 and 2 and all
but *Naughty* 10-09 in run 3. So no change to the subtraction can reach 30 in run 3. Counting
*Throttled* as right, its ceiling is 26.

Production's own mentions say the same more sharply. Its 9 misses are the 9 later signings that
ran **before 09-17**, when NEU-1360 added the mentions contract: *Copperhead* 09-15,
*Deadlocked* 09-01, *Lincoln in the Bardo* 09-04, *Love Love* 08-27, *Old Friends New Friends*
09-12, the three *Seasons* calls and *Supermax* 09-02. None of their stories has a `story_person`
row. **Of the 28 later signings that ran with the contract, the check re-routes all 28.** On
production's replies, what limits the check's recall is whether the stage extracted mentions for
the story. Since the contract it usually has: of the 66 decisions in this set made after 09-17,
two have no mention rows (*Egg Baby* 09-23 and *Miami Vice '85* 09-18, both new-event).

## The continuation calls: the recap, and more than the recap

A re-routed continuation call is not harmless. Its stories go to the create branch, where a
name left unrecorded becomes a **new casting card** for a beat the trades ran long ago, or for
no signing at all. These are the triggers:

| Call | Re-routed in | Re-routed by | What the story is |
|---|---|---|---|
| *Days of Thunder 2* 08-31 | runs 1, 2, 3 | Tom Cruise (all runs), Randy Quaid (runs 2, 3) | Randy Quaid criticising Anne Hathaway's casting; Cruise is the lead, on no card |
| *Days of Thunder 2* 09-01 | runs 1, 2, 3 | Randy Quaid (all runs), Tom Cruise (runs 1, 3) | the same |
| *The Princess Diaries 3* 08-20 | runs 1, 3 | Anne Hathaway | Hathaway on Julie Andrews passing; Hathaway is the lead, on no card |
| *Bad Fairies* 10-17 | run 2, production | Cynthia Erivo | coverage of the voice-cast addition; Erivo is the lead |
| *Boutique* 11-12 | runs 1, 2, 3, production | Paul Giamatti | an AFM market roundup naming the lead |
| *The Hunt for Gollum* 11-11 | runs 1, 3, production | Viggo Mortensen (and "Aragorn" in run 1 and production) | Jamie Dornan on being cast as Aragorn; Mortensen is the earlier Aragorn |
| *The Hunt for Gollum* 11-12 | runs 1, 3, production | Viggo Mortensen | the same |
| *Pawn Shop* 10-13 | run 3, production | Gilbert Trejo | Danny Trejo's son quoted about the film |
| *Gods Don't Give Gifts* 11-06 | runs 1, 2, 3, production | Claire Boucher | coverage of Grimes's cameo; the card records her as `grimes` |
| *Better Than the Movies* 09-30 | production | David Iacono, Beatrice Kitsos | an interview with the source novel's author; the card is "Judy Greer & Four Others", and the four are not in its `subject_key` |
| *Playmates* 10-09, over-merge, not a signing | production | Jessica Biel | Hugh Hefner's widow asking Biel to reconsider the role |

That is 7, 5 and 8 continuation calls in runs 1, 2 and 3, and 7 on production's mentions.

Three kinds, and the ticket anticipated only the first:

- **The recap.** A lead cast before the film was tracked, on no card: Cruise, Hathaway, Erivo,
  Giamatti. This is the hazard *Love Love* and *Supermax* stood for.
- **A person named on the casting beat who did not join.** A critic of the casting (Quaid), a
  relative (Trejo), a past holder of the role (Mortensen), a person asked to leave it (Biel).
  The mention's `event_type` is `casting` because the story is about a casting, so the
  department filter does not catch them.
- **A card that records its own beat under other names, or fewer.** Grimes is on the card as
  `grimes` and named in the story by her legal name. *Better Than the Movies*' card took only the
  four names its headline spelled out. `subject_key` is a string match (`normalize_name`), so
  both read as new.

On production's mentions the rate is worst where the check would run in practice: **7 of the 17
continuation calls after 09-17 re-route**, against 28 of 28 later signings. The check separates
"names somebody not on the card" well. It does not separate "reports somebody joining".

## The variant: subtracting TMDB's cast too

The recap is the hazard the ticket named. The obvious repair is to subtract the film's TMDB cast
as of the call as well, so a lead TMDB already lists does not read as new (`--subtract-tmdb`;
today's cast credits less those `catalog.film_credit_change` added after the call).

It removes the recap leaks and most of the signal with them. The scorer prints these counts
with `--subtract-tmdb`; their CSVs are not committed:

| Set | Replies, runs 1 / 2 / 3 | Production mentions |
|---|---|---|
| over-merge, later signing, re-routed | 13 / 10 / 10 | 8 |
| continuation, re-routed | 4 / 3 / 6 | 4 |

TMDB often lists a signing before the cluster stage sees the trade story. On *Bad Influence*,
`catalog.film_credit_change` records TMDB adding John Cho and Ethan Suplee at 07:25 on 10-30,
hours before that day's link run, and neither change was carded (credit attachments wait for a
story to confirm them, INV-4). Read from the table directly, not from a committed file. So a
TMDB credit says nothing about whether the story is the signing. The variant is rejected. The leaks it leaves
are the second and third kinds above, which no cast list reaches.

## Where the re-routes would have landed

Every re-route in this scoring would have opened a new card, not joined a catalog one. The
create branch's catalog lookup (`_catalog_dedup_target`) matches a catalog credit event naming
one of the group's names. Every catalog `casting` name is already in `recorded_cast`, so a
re-route's left names can only overlap a catalog `crew_attached` card, and none did. (Handing
the create branch every casting-beat name rather than only the left ones would match a catalog
card on 3 or 4 later signings per run, by a recapped name.)

## New-event calls

Not a threshold, but worth recording. On the new-event set, where production formed a new
casting event, the replayed model often attached instead. The check re-routed 16, 17 and 16 of
those attaches: every one in runs 1 and 2, and 16 of 20 in run 3. Run 1 ends with all 32 as new
casting events. That is the same recall as on the later signings, from the other side.

## What next

- **The check is the right shape, with the wrong question.** "A name not on the card" is the
  question this scoring answered, and follow-up coverage names people not on the card, or on it
  under another spelling. The
  question that separates the sets is "who does this story report as joining", which is the
  rewording NEU-2743 tried in the prompt's grouping half and the model did not apply. The
  extraction half is where the stage is reliable. A mention field that says so, for example a
  `joining: true` on a casting mention, would let this same check read only those names. That
  changes the mentions contract and so `CLUSTER_PROMPT_VERSION`, which the ticket rejected for
  the attach group's `cast`. The difference is that this would ask for extraction, not a
  grouping judgement. It needs its own replay, scored with this script once the field exists.
- **Restricting the check to the headline** (re-route only when the unrecorded name is in the
  story's title) was not tried. *Days of Thunder 2*'s "Randy Quaid Says Anne Hathaway…" shows
  why it would not be enough on its own.
- **The 27 over-merged events stay as they are.** Repair was out of scope here, as it was for
  NEU-2743.

## What this note does not cover

- **A model call.** Every number is from replies already paid for or from production's own rows.
- **Per-call reading of the continuation set.** The leaks above were read; the 10 to 17
  continuation calls the check correctly kept were not.
- **The decision-cast rebuild is close, not exact.** `subject_key` is read as it stands today, and
  a catalog event's key grows when a later story attaches to it. A story-sourced event's key is
  written once, at create. TMDB's cast as of the call misses a credit removed since.
