# ADR-0036 — The link stage runs hourly, and the daily run rechecks rejections whose candidates gained a film

**Status:** Accepted 2026-12-16 (NEU-3057). Follows NEU-3040's replay,
[`2026-12-15-neu-3040-link-cadence.md`](../measurements/2026-12-15-neu-3040-link-cadence.md),
and its spec's [*If the rule says to switch*](../specs/NEU-3040-hourly-link-cadence.md#if-the-rule-says-to-switch).
Amends [ADR-0033](0033-a-rule-may-reject-a-story-only-the-model-links-one.md) and
[ADR-0035](0035-a-classifier-rejects-the-model-judges-identity-the-cluster-call-judges-news.md)
in one respect: a link-call rejection is no longer final. Leaves
[ADR-0031](0031-prefect-schedules-the-jobs-from-a-worker-and-a-deploy-is-gated-on-live-runs.md)'s
deploy gate as it is. **Ships after NEU-3048**, whose seven nightly runs validate
`identity>cluster-news` on the daily cadence; a cadence change during them would spoil its
figures.

## Context

Stories are fetched every hour, but link, cluster and summarize ran only in the daily job, so a
story waited a median of 14.1 hours between fetch and publication. NEU-3040 replayed four
training weeks under `identity>cluster-news` and found that linking and clustering every hour,
with a daily recheck, scores event F1 0.722 and recall 0.684 against the daily cadence's 0.731
and 0.680, inside its 0.03 tolerance, projects at $18.40 a month against $15.43, and publishes
in a median of 6 minutes.

Without the recheck the hourly cadence loses about a tenth of recall on the last week. A film
often enters the catalog after its story, and a story judged before its film exists is rejected
for good: the link stage selects `pending` stories only. In the training weeks 96 of 405
should-publish stories were fetched before their film; the recheck recovered 79.

## Decision

**The hourly job links, clusters and summarizes.** It is `feeds → link → synthesize`,
fail-fast, as the daily job is `tmdb → feeds → link → synthesize`. Summarize runs where cluster
does because nothing is published without a summary. `notify` and the digests keep their
schedule: they read what the daily job published, and now also what the hours before it did.
`orchestration/flows/deployments.py` is unchanged but for its comment: the hourly row already
runs `pipeline_run hourly`, and the mode is what changed.

**One link and synthesize run at a time.** The two jobs overlap whenever the daily job runs.
Two link runs at once would judge the same pending stories twice, and two cluster calls or synthesize
runs over one film could each write its event or summary. So both stages run under one Postgres
advisory lock (`ingest/link_lock.py`), held on its own connection from before `link` to after
`synthesize`. **The daily job waits for it**: its run carries the recheck and the day's TMDB
changes. **The hourly job skips** both stages when the lock is taken, and succeeds: the run
holding it is linking the same stories. The connection is closed, never pooled, when the stages
end, so the lock goes with it, as it does with a process that dies. The `/admin/ingest/link`
and `/synthesize` triggers do not take it.

**The daily run's recheck.** Before the daily link run selects its pending stories it reopens
every story that is all of:

1. a **recheckable rejection**: the link call's own (`link_decided_by = 'model'` and a link-call
   note: `no-match`, `mention`, `not-news[:<category>]`, `below-floor`, `out-of-list`,
   `no-decision`), or a rejection for having no candidates (`no-candidates`);
2. inside the link stage's recency window;
3. retrieved, on that run's index, a film created after its verdict
   (`catalog.film.created_at > news.story.linked_at`).

Never a classifier rejection (the classifier does not read the film), a rule rejection by
`link/rule.py`, a cluster-stage rejection, a manual unlink, or a link to the wrong film. These
carry notes of their own, so the predicate names the link call's notes rather than excluding the
others: a new note anywhere else is not reopened by accident.

Condition 3 reads **retrieval's candidates**, not the ranker's top 2 that the identity link
call is offered, as D-3040.2 did. Retrieval's set holds the ranker's, so the recheck reopens
every story the replay rechecked and some it did not: those whose new film the ranker would
leave out. Each of those costs one link call and is rejected again, and is not reopened for that
film again, since its new verdict postdates it. Reading the ranker's set instead would add a
second inference-service call to the daily run, for the stories retrieval kept, to save a few
link calls, and would put the recheck's decision in the service rather than in the app's own
retrieval. **The validation ticket counts reopened stories and how many link**, so the cost of
this departure is measured against the $18.40 projection rather than assumed.

**What a reopened story records.** The recheck clears every verdict column (`link_status` back
to `pending`; `film_id`, `link_confidence`, `link_note`, `linked_at`, `link_decided_by`,
`link_rule` and `link_basis` to NULL) and keeps what they said in a new column,
`news.story.link_reopened`: `{reopened_at, films, verdict: {decided_by, decided_at, note,
rule}}`, where `films` are the ones that triggered it. The link stage then judges the story as
it judges any pending story, so `link_decided_by` and `linked_at` describe the **new verdict**,
and `link_reopened` says there was an earlier one. Only the last reopening is kept. `news_score`
is left as it was; the classifier writes it again when it scores the story.

**Counts.** A reopened story is a pending story to the link stage, and is counted as one: in
`processed` when the link call judges it, out of it when retrieval or the classifier rejects
it first, in retrieval and classifier health, and in the run's linked and rejected totals. The
daily run's detail line adds `reopened N for the recheck`.

**The health checks read a trailing window.** Retrieval health and classifier health refuse
to judge fewer than 50 stories, and an hour brings about 10. A run under the minimum is now
judged together with the link runs before it: the newest earlier health rows, until the window
holds 50 stories, inside 24 hours (`ingest/health_window.py`). A run that reaches 50 alone, as
the daily run does, is judged alone, as before. The oldest row the window reaches is taken only
in the share it needs, so the daily run's 200 stories do not dilute the hours after it. A breach
judged over more than one run says so in its message (`(over the last N link runs)`). The rule
audit already reads a 7-day window and is unchanged.

A failed link run stops its chain before `synthesize`, so a breach that kept failing the hourly
job would stop publication until it aged out. Two rules prevent that: **a run that finalized
`failed` is left out of later windows**, since its fault has been reported, and **a run that
judged no story is not judged**. A fault that persists fills the new window within a run or two
and fails it again; a fixed one stops failing at once.

**Summaries are not refreshed.** A summary is written once, from the stories its event holds
then. NEU-3040 counted 12.7% of the events the hourly cadence creates gaining a story at a later
step, against 5.4% daily, but not how many of those summaries a later story would change.
Refreshing would change `synthesize`'s selection, which takes only events without a summary, and
rewrite text a digest may already have mailed. The validation ticket reads how many published
summaries miss a story in production; a refresh is its own ticket if that number warrants it.

**Deploys keep the gate.** The worker's gate refuses a deploy while a run is live, and runs are
now live for a few minutes every hour, as the hourly feeds pass already was. A refused deploy is
redeployed by hand once the run ends (`AGENTS.md` → *The deploy gate*). While the daily job
waits for the lock, the hourly job's run row is live, so the gate refuses then too.

**NEU-3045** groups near-duplicate stories within one film's batch. Hourly batches are smaller,
so if it ships it must compare against existing events as well. Nothing here depends on it.

## Alternatives rejected

- **Plain hourly, no recheck.** Simpler, but it loses about a tenth of event recall to late
  films, with no sign that it has.
- **Link hourly, cluster daily.** The same recall loss, and nothing reaches a reader sooner.
- **Holding every unmatched story `pending` until the daily run.** The same answer, with a new
  state to describe and a pending set that never empties.
- **Excluding by the run rows**: skip or wait while another `link` run is live. Check-then-act:
  two jobs starting together each see the other not yet running. The lock is atomic.
- **A 24-hour window for the health checks.** A collapse that starts this hour would be
  diluted among 23 healthy ones and fire hours late. Counted in stories, the window is as short
  as the minimum allows.
- **Counting a failed run's row in later windows.** It would fail every hourly run, and so stop
  every summary, until 50 newer stories pushed it out, hours after the fault was fixed.
