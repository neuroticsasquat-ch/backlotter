# Replaying the reworded casting rule — 2026-12-03

> NEU-2743. It tests the fix that `2026-12-03-neu-2741-casting-over-merge-cause.md` chose:
> rewrite the cluster prompt's casting rule so the test is who a story reports as newly joining,
> not who it names. The 95 decisions that note read (92 distinct calls) were sent again under the
> current rule and under the candidate, three times each, to the production pair
> (`deepinfra`, `deepseek-ai/DeepSeek-V4-Pro`, which answered every cluster call in the window).
> Payloads are Section E of `2026-12-03-neu-2741-queries.sql`. The script is
> `scripts/replay_cluster_casting_rule.py`. Each call's outcome under both rules is a row of
> `2026-12-03-neu-2743-replay.csv`, 285 rows: 95 decisions times 3 runs. The run made 570
> calls and cost $1.47. Every reply is in `2026-12-03-neu-2743-replies.jsonl.gz`, and the script
> rebuilds the CSV from it without a model call (`--rescore`).
> The right answer comes from two places: whether an over-merge call was a later signing is the
> decisions CSV's `later_signing`; which stories a decision placed, and which event production
> attached them to, are Section E's `placed` and `was_existing`. Both come from the same query
> file.

## Outcome

**The candidate does not clear the thresholds, so the prompt is unchanged.** It roughly doubles
the right answers on the two sets it was written for, and moves no follow-up coverage into a new
casting group. But it still attaches most later signings:

| Set (right answer, from `...-neu-2741-decisions.csv`) | Calls | Current rule, runs 1 / 2 / 3 | Candidate, runs 1 / 2 / 3 | Threshold |
|---|---|---|---|---|
| over-merge, later signing (a new casting event) | 37 | 0 / 1 / 1 | **17 / 10 / 16** | at least 30 |
| over-merge, not a signing (attach) | 2 | 1 / 1 / 2 | 1 / 1 / 2 | — |
| new-event (a new event) | 32 | 15 / 13 / 11 | **23 / 23 / 24** | all 32 |
| continuation (attach) | 24 | 17 / 14 / 16 | **18 / 17 / 18** | at least 22 |

All three thresholds fail in every run, and the first by the widest margin: the best run formed a
new casting event for 17 of the 37 later signings, against 30 required. By the ticket's own rule
this ends with this note and no prompt change. The fallback is next, and this replay changes
how it should be built (see [What next](#what-next)).

A reply that put a decision's stories in more than one group (`divided`) counts as wrong. For a
later signing that understates the candidate a little. Counting a divided reply as right whenever
one of the stories landed in a new casting group gives 18 / 12 / 19, still far short of 30.

The continuation threshold fails under both rules. That failure is not about casting: see
[The continuation calls](#the-continuation-calls).

## The replay does not reproduce production

Read every number above as a comparison between the two rules, not as a forecast of production.
The replay of the **current** rule is the control, and it does not do what production did:

- **New-event calls.** Production formed a new event on all 32. The replay of the current rule
  formed one on 39 of 96 (41%), and on all three runs for only 5 calls.
- **Over-merge calls.** Production attached all 37 later signings. The replay of the current rule
  formed a new casting event for them 2 times out of 111. It attached 99 times, left the stories
  out of every group 8 times and divided them twice, so it reproduces the defect almost exactly.
- **Stories placed nowhere.** Under the current rule, 17 replies left a decision's stories out of
  every group (`missing` in the CSV). The candidate left out none.

So the replayed model leans further toward attaching than production did. Three differences
could explain it, and the replay cannot separate them:

- **The prompt grew during the window.** The mentions contract was added on 09-17 (NEU-1360) and
  the organisations contract on 09-22 (NEU-1445). Every replay call carries both, including those
  for calls that ran without them. The casting paragraph itself did not change in the window.
- **The rebuild is close, not exact.** Story order, rejected and held stories, and `occurred_at`
  are reconstructed, as the NEU-2741 note says.
- **The model is not deterministic.** One call can go either way from run to run. Under the
  candidate, 20 of the 37 later signings went both ways across the three runs.

All three apply to both rules equally, so the comparison between them stands. It also means a
threshold drawn from what production did is harder to clear in replay than in production. That
is not enough to call a near-miss a pass, and 17 of 37 is not a near-miss.

## The later signings, call by call

How many of the three runs formed a new casting event for each call. The candidate's other
outcomes are `attach #k` (the event number the call was shown) or `divided` (the decision's
stories went to more than one group; not a **Split beat**, which is one beat recorded as two
events).

| Film, run | Current rule | Candidate | The candidate's other outcomes |
|---|---|---|---|
| *Bad Influence*, 10-30 | 0/3 | 0/3 | attach #1 ×2, divided ×1 |
| *C.L.A.Y.*, 11-04 | 0/3 | 0/3 | attach #1 ×3 |
| *Compassionate Release*, 11-10 | 0/3 | 1/3 | attach #1 ×2 |
| *Copperhead*, 09-15 | 0/3 | 0/3 | attach #1 ×3 |
| *Deadlocked*, 09-01 | 0/3 | 1/3 | attach #1 ×2 |
| *Deadlocked*, 09-26 | 0/3 | 1/3 | attach #1 ×2 |
| *Egg Baby*, 10-22 | 0/3 | 3/3 | — |
| *Iron Jane*, 10-23 | 0/3 | 0/3 | divided ×3 |
| *Lincoln in the Bardo*, 09-04 | 0/3 | 1/3 | attach #1 ×2 |
| *Lizard Music*, 10-16 | 1/3 | 3/3 | — |
| *Lizard Music*, 10-31 | 0/3 | 1/3 | attach #2 ×1, divided ×1 |
| *Love Love*, 08-27 | 0/3 | 2/3 | attach #1 ×1 |
| *My Jesus*, 11-10 | 0/3 | 2/3 | attach #1 ×1 |
| *Narcs*, 09-26 | 0/3 | 2/3 | divided ×1 |
| *Narcs*, 10-14 | 0/3 | 0/3 | attach #1 ×3 |
| *Naughty*, 10-08 | 0/3 | 1/3 | attach #1 ×2 |
| *Naughty*, 10-09 | 0/3 | 2/3 | attach #1 ×1 |
| *Naughty*, 10-22 | 0/3 | 0/3 | attach #1 ×3 |
| *Naughty*, 10-23 | 0/3 | 1/3 | attach #1 ×2 |
| *Old Friends New Friends*, 09-12 | 0/3 | 2/3 | attach #2 ×1 |
| *Old Friends New Friends*, 10-02 | 0/3 | 3/3 | — |
| *One Night Out*, 10-17 | 0/3 | 1/3 | attach #1 ×2 |
| *PREPPY*, 10-16 | 0/3 | 0/3 | attach #1 ×3 |
| *PREPPY*, 10-24 | 0/3 | 1/3 | attach #1 ×2 |
| *Playmates*, 10-07 | 0/3 | 0/3 | attach #1 ×3 |
| *Pumping Black*, 10-15 | 0/3 | 0/3 | divided ×3 |
| *Scapegoat*, 09-26 | 0/3 | 2/3 | attach #1 ×1 |
| *Seasons*, 08-21 | 0/3 | 1/3 | attach #1 ×2 |
| *Seasons*, 08-28 | 0/3 | 0/3 | attach #1 ×3 |
| *Seasons*, 09-02 | 0/3 | 0/3 | attach #1 ×3 |
| *Supermax*, 09-02 | 0/3 | 2/3 | attach #1 ×1 |
| *Survive: The Game*, 11-05 | 0/3 | 0/3 | attach #1 ×3 |
| *The Decline of F\*cking Western Civilization*, 10-17 | 0/3 | 1/3 | attach #1 ×2 |
| *Throttled*, 10-08 | 0/3 | 2/3 | attach #1 ×1 |
| *Throttled*, 10-30 | 1/3 | 3/3 | — |
| *Untitled Fred Astaire Biopic*, 10-02 | 0/3 | 3/3 | — |
| *Upgraded 2*, 11-12 | 0/3 | 1/3 | attach #1 ×2 |

Under the candidate, **5 calls formed a new casting event on every run, 12 on none, and 20 on
one or two.** The 12 that never did are the ones the rewording leaves fully in place. They are
mostly "followed" calls in the NEU-2741 note: *C.L.A.Y.*, *Narcs* 10-14, *Naughty* 10-22,
*PREPPY* 10-16, *Playmates*, the two *Seasons* and *Survive: The Game* all name the earlier cast
in the title or in a recap. *Copperhead* is a "rounds out the cast" story. The three `divided` calls
(*Iron Jane*, *Pumping Black*, one *Bad Influence*) put the stories in two groups. None of those
replies put the signing in a new casting group.

## The new-event calls

The candidate formed a new event on 70 of 96 (73%), against 39 (41%) under the current rule, and
on all three runs for 18 calls against 5. Its misses are almost all attaches. Two calls attached on
every run under both rules: *Egg Baby* 09-23 and *Your Heart Is a Hummingbird* 11-11. Three more
missed on at least two runs under both: *Old Friends New Friends* 09-11 (formed a new event once,
under the current rule), *Ghost Rider* 10-28 and *The Housemaid's Secret* 09-01. The threshold, that all 32 still form a new event, is missed by 8 to 9 calls
in every run. Under the current rule, which production was running when all 32 were formed, it is
missed by 17 to 21.

## The continuation calls

**No continuation call put a story in a new casting group under the candidate, in any run.**
That includes the six divided replies: each put the stories in an existing event and an `other`
or `off_topic` group (the CSV's `new_in_new_casting` column). That was the risk the ticket
named. Coverage that follows from a signing already in the event would
have been dropped as `casting-recorded`, and it did not happen. The current rule did it once
(*Tangled*, 08-17, run 1: the story reporting a second casting without naming who).

The continuation threshold still fails, at 17 or 18 of 24 under the candidate and 14 to 17 under
the current rule. The misses are not casting groups. They are `new other` or `new off_topic`
(*Avengers: Secret Wars*, *Better Than the Movies*, *Sicario 3*, *Otherwise Engaged*, *Boutique*,
*Darlington*, *The Journeyman*), `divided` (*Days of Thunder 2*, *The Hunt for Gollum* 11-11,
*Gods Don't Give Gifts*), or once an attach to the wrong event (*The Hunt for Gollum* 11-12,
run 2, `attach #7` for `#6`). Those calls placed follow-up coverage (an interview, a market
report, a reaction) outside the casting rule's reach. Both rules miss them about equally, so the candidate
neither causes nor fixes them.

## What the model returns when it attaches

The ticket rejected a cast comparison in the attach branch because nobody knew whether the model
returns `cast` on an attach group. The replay answers that: **almost never.**

| | Attach groups | With a `cast` list |
|---|---|---|
| Current rule, all sets, all runs | 204 | 14 |
| Candidate, all sets, all runs | 142 | 7 |
| Later signings attached, both rules | 158 | 13 |

The output contract asks for `cast` "for a casting event" and attach groups carry `"type": null`,
so this is the contract read literally. **A check on an attach group's `cast` would have nothing to
compare in more than nine attaches in ten.**

The mention tuples are a different matter. The same replies list every person a story names, each
with the beat they are named against. On **148 of the 166** over-merge attaches (both rules, all
runs), the placed stories carry `event_type: casting` mentions in the Acting department. They
list the new performers together with the recapped cast: *Bad Influence* 10-30 gives John Cho,
Ethan Suplee, Danny Jolles and Arnas Fedaravičius, then Xochitl Gomez, Madeleine McGraw and Jack
Champion, the three already on the event. Production writes those tuples to `news.story_person`
already. Those counts are read from the replies file.

## What next

The fallback the NEU-2741 note and the ticket named is a check in the attach branch of
`apply_cluster_decisions`, and it is now the next thing to design. NEU-2744 scored it offline,
and it missed its thresholds (`2026-12-03-neu-2744-casting-reroute.md`). This replay changes how:

- **Read the mentions, not `cast`.** For an attach to a casting event, take the placed stories'
  casting-beat mentions, subtract the names the event (or the film) has recorded, and send the
  stories to the create branch when a name is left. The create branch then decides with the cast
  comparison and catalog lookup it already has. Asking the model to return `cast` on attach groups
  would also work, but that changes the output contract (and `CLUSTER_PROMPT_VERSION`), and the
  mentions are already there.
- **It narrows ADR-0004**, as the NEU-2741 note says: the code would overrule a model's attach and
  send it to the create branch, without deciding attaches in the model's place.
- **The recap is the hazard.** The mentions carry the cast already announced, so the subtraction
  is only as good as the event's recorded cast. A lead cast before the film was tracked, who is on
  no event, would read as new. That is *Love Love* and *Supermax* in the NEU-2741 note.
- **This replay set can test it without a model call.** The committed replies hold the
  mentions, so the check can be scored against the same 95 decisions offline.

The candidate rule is kept in the script as `_CANDIDATE_CASTING_RULE`. It roughly doubled the
right answers, so it may be worth shipping alongside the check, but the ticket's thresholds do
not allow shipping it alone.

## `CLUSTER_PROMPT_VERSION`

Not bumped, because the prompt did not change. It would not have needed a bump if the candidate
had shipped either. The version is stamped on `story_person` and `story_entity` rows so a
re-extraction can tell which **extraction** contract wrote them: NEU-1360 bumped it for the
mentions contract and NEU-1445 for the organisations contract. The casting rule decides grouping
only. A mention's `event_type` is still `casting` for the same beats, so rows written before and
after would mean the same thing.

## What this note does not cover

- **The fallback itself.** Neither the mentions check nor its subtraction was built or scored.
- **Other wordings.** One candidate was tried. A stronger one, or one paired with a cast list in
  the payload, was not.
- **Payload changes.** Showing each casting event's recorded performers, or dates, was left out
  of scope by the ticket and was not tried.
- **Reading why the twelve held out.** The calls the candidate never moved were listed, not
  re-read.
