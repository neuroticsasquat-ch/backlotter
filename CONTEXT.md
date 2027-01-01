# Upcoming Movies — Domain Context

The backend ingests upcoming-film metadata (TMDB) and entertainment news, links stories to
films, clusters them into events, and summarizes those events for the tracker. The web app
(`frontend/`) renders them; the terms it adds or presents differently are in the *Web* sections
at the end. A term both sides use has one entry, wherever it sits.

## Language

### Pipeline shape

**Stage**:
One of the four named steps at which the pipeline consults a model: **link** (story → film),
**cluster** (linked stories → event), **summarize** (event → published summary), and
**resolve** (an ambiguous person mention → the right person). Each has its own quality bar and
is configured independently. The set is closed, and enforced as such in the schema, which also
allows the retired `source_judge` so its past cost rows stand.
_Avoid_: step, phase, pass.

**Arrangement**:
One way of dividing the pipeline's jobs (name the film, judge **news value**, group stories
into events, summarize) among pre-model steps and model calls, with the model for each call.
Today's four **stages** are one arrangement, not the only possible one.
_Avoid_: pipeline (that's the code that runs one), configuration, variant, architecture.

**Logical call**:
One request a stage makes of a model, counted **once** however many HTTP attempts it took.
Its latency is the total wall-clock the pipeline experienced, retries included — that is the
number that decides whether a provider is viable for a daily publish — and its retries are
kept visible separately as `attempts` rather than hidden inside that figure. The grain of
`ingest.llm_call`, and the unit a `parse_ok` outcome hangs off.
_Avoid_: request, attempt (that's the retry, not the call), round-trip.

**Truncated**:
A reply that stopped because it reached the `max_tokens` ceiling rather than because the model
finished, or whose visible part ran past the stage's own ceiling where the model was given
**thinking headroom**. Recorded per logical call, and only meaningful *beside* `parse_ok`: unparseable output
means two opposite things depending on it — the reply ran out of room (raise the ceiling, or
shrink the batch), or the model cannot hold the output format (change model). Providers spell
the signal differently, `finish_reason: "length"` against `stop_reason: "max_tokens"`, so what is
stored is the predicate rather than either spelling. It is recorded and never acted on: the four
stages keep their four different parse-failure behaviours.
_Avoid_: cut off, incomplete, over-length, capped.

**Effort**:
How hard a stage asks its model to think before it replies, on a provider that has such a
setting. Set per stage and optional: unset means the model's own default. A stage on a provider
without the setting ignores it.
_Avoid_: reasoning level, thinking budget, depth.

**Thinking headroom**:
The room a request is given, above the stage's own reply ceiling, for the thinking a model does
before it replies. A measured property of the model, not a setting, so the stage's ceiling
still bounds the visible reply alone.
_Avoid_: thinking budget, buffer, padding, slack.

**Refusal**:
A reply the provider would not produce, on safety grounds. It is a failed **logical call**,
not a parse failure: the model was never asked to hold the output format. It is never answered
from another model.
_Avoid_: decline, block, empty reply, safety error.

**Provider**:
The host a stage's model is served by — `anthropic`, `deepinfra`, `deepseek`. It is a
*separate* axis from the model: the premise of the gateway work is that two providers serve the
same open weights at different prices and under different cache economics, so a model id alone
identifies nothing billable. Hence `(provider, model)` is the key everything cost-shaped hangs
off — `pricing._RATES`, the `ingest.llm_call.provider` column, and the per-stage `*_PROVIDER`
settings. Rates are never shared across providers, and never defaulted from one.
_Avoid_: host, vendor, reseller, backend.

**Gateway**:
The one object a pipeline holds instead of a client: it answers "which **provider** serves this
**stage**, and what do I call it with". It exists because a pipeline is not a stage — one
`run_link_ingest` spans link, cluster and resolve — so a single client threaded down could
never carry three independently configured providers. Its clients are pooled per provider, not
per stage, and it **never falls back**: a stage whose provider has no credential fails, because
answering it from another provider would attribute that provider's cost, latency and coverage
to the one that never ran. Failing is a *startup* event, not a run one — both
entrypoints (the app's lifespan and the scheduled-task process) assert every stage's
`(provider, model)` is priced and credentialed before any work begins, so a misconfiguration
costs a container that will not start rather than a publish half-committed when it stops. It
resolves the provider only; the model stays an argument, so the eval harnesses keep sweeping
models without going through config.
_Avoid_: router, proxy, factory, client (that's the thing it hands out).

**Stable prefix**:
The part of a stage's request that a builder promises does not vary between calls — in
practice its instructions. Every adapter must serialize it first and unmodified, which is the
one requirement that satisfies both explicit caching (Anthropic marks a `cache_control`
breakpoint) and automatic caching (DeepInfra and DeepSeek match the longest byte-identical
prefix). Named as a requirement, not a mechanism: `Prompt.stable_prefix` is what the four
builders emit, and no builder names `cache_control`. Whether a prefix is actually cached is a
fact about the provider's minimum cacheable length, not about the request — today all four
sit below it, and the contract being inert is expected.
_Avoid_: system block, cached block, `cache_control` (all vendor mechanism, adapter-internal).

**Heartbeat**:
A write that says *this run is still alive*, as distinct from *this run produced something*.
`ingest_run.last_progress_at` carries both meanings and the second one is the newer: the sweep's
enumerate phase spends 30–70 minutes issuing one credits request per seed person without
admitting anything, so a column advanced only by output stays `NULL` through exactly the
stretch a staleness rule most needs to read. Every sweep per-item loop therefore ticks a
time-throttled heartbeat regardless of outcome, and `mark_stale_runs_cancelled` expires a run on
`COALESCE(last_progress_at, started_at)`. The invariant is what makes one tight window serve a
4-minute feeds pass and a 6-hour sweep alike: a live run is never quiet for longer than the
heartbeat interval. Cadence is in **time**, not items — the window it feeds is a time window,
and a per-N-items throttle makes the guarantee depend on how fast that particular loop happens
to be.
_Avoid_: progress (that's the output meaning, and the reason the column was ambiguous),
keepalive, liveness probe, ping (that's the deadman).

**Job**:
One `pipeline_run` mode on its schedule: **hourly**, **providers**, **sweep**, **purge**,
**daily**, **notify**, **digest daily**, **digest weekly** and **images**. A job is what is scheduled, what
has a deadman, and what can be made to wait for another job. One execution of a job is a *run*,
and a run is what `ingest_run` records, one row per pipeline the job drives, so the daily job's
run is four rows. A job is not a stage: the daily job crosses all four stages, and the sweep
crosses none.
_Avoid_: slot, scheduled task, task (all name the scheduler, which has changed once and may
again), mode (that's the command-line argument), flow (the scheduler's wrapper around a job).

**Worker**:
The process that starts jobs, in a container of its own beside the API. It exists so that a
deploy of the API cannot end a run, and so that the deploy which *can* end one, the worker's own,
is the one the **deploy gate** guards. A run started from the admin trigger endpoints is not the
worker's: it lives in the API process and is outside the gate.
_Avoid_: scheduler (that's the server that tells the worker when), runner, cron container.

**Deploy gate**:
The check a deploy must pass before it may replace a container that runs jobs: it refuses while
any run is *live*, meaning `running` and heard from inside the staleness window the **heartbeat**
feeds. It fails closed. A run that died without finalizing keeps refusing deploys until the
window expires, and a gate that cannot reach the database refuses too. A refusal is the gate
working, not an incident. Nothing retries a refused deploy.
_Avoid_: deploy lock (nothing is held), freeze, maintenance window.

**Total stage failure**:
A stage that produced **nothing at all** yet recorded failures — the case where per-item
isolation degenerates into "discard everything and report success". It is the one condition a
pipeline *chooses* to finalize a run `failed` on, reading its own counters, as opposed to a
crash the background wrapper catches. It is what makes the daily chain abort before the next
stage and ping the deadman down. A *partial* failure is not one: the survivors committed,
so the run succeeded.
_Avoid_: outage (that's the cause, not the observation), batch failure.

**Lossy stage**:
A stage whose failed item gets no second chance, so one failure is enough to declare a total
stage failure. **link** is the only one: a story it never links ages out of the recency window
and is never retried, so a missed run really can lose it.
_Avoid_: retryable (that's the opposite), transient.

**Self-healing stage**:
A stage whose failed item is re-selected unconditionally on the next run, so declaring a total
stage failure takes more than one failed candidate. **cluster** and **summarize** are both.
Without that denominator, one permanently bad film or event on an otherwise empty backlog
would fail the whole chain every day and publish nothing at all.
_Avoid_: idempotent (that's about re-running, not about failures).

### Candidate retrieval

**Candidate set**:
The small set of films offered to the **link** stage for one story, selected by lexical match
before the model sees anything. A story's candidate set is its own — two stories in the same
batch carry different ones, and the model names a film by its position within that story's set.
_Avoid_: shortlist, roster (that was the full-catalog prompt prefix this replaced), matches.

**Squash-fold**:
A title or headline lowercased and stripped of *all* punctuation and whitespace, so
`Naga Bandham` and `Nagabandham` both become `nagabandham`. Compared as a substring, not for
equality, and only for titles of at least six folded characters — short ones would match inside
unrelated words. It is the whole of retrieval's normalization story beyond tokenization.
_Avoid_: slug, normalize (too broad — tokenization normalizes too), fuzzy match.

**Search fold**:
The form public search matches on: a title or name lowercased, with Latin diacritics mapped to
their base letter and every non-alphanumeric dropped, so `Shōgun` / `Spider-Man` become
`shogun` / `spiderman`. Stored beside its source column as a generated `<col>_fold` and indexed
with a `pg_trgm` GIN (NEU-1469, ADR-0020); the query is folded the same way in Python
(`_normalize_query`) and substring-matched with `LIKE`. Not the **squash-fold**: that is
retrieval's, keeps accents, and lives in memory per run. The two are different functions on
purpose and neither should be made to serve the other's caller.
_Avoid_: normalized title (which fold?), slug, unaccent (the extension is not used).

**Initialism collapse**:
A run of two or more `<letter><separator>` pairs — `.` or `/`, letters only — read as one word
before tokenizing, so `F.A.S.T.` yields `fast` and `S/H/V` yields `shv`. Applied to titles and
story text alike, because the index can only join spellings both sides tokenize the same way.
Declines below three collapsed characters: the collapse invents a token the text never
literally contains, and at two `U.S.` would match every film with `us` in its title.
_Avoid_: acronym expansion (nothing is expanded), abbreviation handling (too broad).

**Out-of-list reply**:
A classifier reply naming a candidate number that story's set does not offer — a number
valid only in another story's list, or none at all. Rejected rather than coerced to the
nearest candidate, and stamped `link_note = out-of-list` so a numbering regression stays
distinguishable from the `no-match` the model never actually reached. Expressible only
because numbering is per story; the global roster had no local scope to fall outside of.
_Avoid_: invalid index, hallucinated film (it may name a real film — just not this story's).

**Labelable set**:
The films a validation-fixture row may name as its `about` subject: the tracked films active
on the fixture's pin date, and no others. It exists because it must equal the set the eval
harness can *score* against — label a film outside it and `validate_linking` aborts rather than
report a miss it would read as the link path's failure. Enforced by one shared
`indexed_tmdb_ids`, so the labeling scripts and the harness cannot drift apart.
_Avoid_: roster (that was the full-catalog prompt prefix, and it is deleted), tracked films
(the catalog holds released ones too), candidate set (that is per story, and narrower).

**Retrieval miss**:
The correct film absent from a story's candidate set. The failure mode retrieval introduces,
and an unforgiving one: **link** is lossy, so a missed story is not linked late, it is lost.
Distinct from the model declining a film it *was* shown, which is an ordinary rejection.
_Avoid_: false negative (that's the model's error, not retrieval's), recall failure.

**Zero-candidate rejection**:
A story rejected because no film cleared the threshold — decided by the lexical rule alone,
with no model call. Carries `link_note = no-candidates` so it stays distinguishable from a
`no-match` the model actually reached, and is deliberately **not** counted as
`StageCounts.processed`, since no classifier decided it — it feeds **retrieval health**
instead. (The run row's own `items_processed` does count it: the stage really did dispose of
the story. Only the total-failure guard reads `StageCounts`.) It is a **rule rejection**, and
the one **rule verdict** the link stage acts on in every mode. `link/rule.py` decides others:
with `LINK_RULE_REJECT_MODE=shadow` the pipeline stores them in `link_rule` beside the
**model verdict** without acting on them (NEU-2952), and with `on` a rule rejection skips the
model and carries `link_note = rule-reject:<rule name>` (NEU-2956).
_Avoid_: auto-reject, unmatched, filtered.

**Link verdict**:
The **link** stage's answer for one story: a link to exactly one film, or a rejection. Two
judgements stand between a story and an event, **identity** and **news value**, and which of
them the link verdict rests on depends on the **arrangement**. In `today` it rests on both. In
`identity>cluster-news` the link call judges identity alone, its link is an **identity link**,
and news value is judged by the cluster call.
_Avoid_: link decision (that reads as the model's reply), match, classification.

**Identity link**:
A link the link call made on **identity** alone. Its **news value** has not been judged: the
cluster call judges it, and drops the story if it has none. A story records which kind of link
it carries, so the cluster call knows what is still owed whatever the setting says by then
(NEU-3047).
_Avoid_: provisional link (every link can still be dropped at cluster), unjudged link
(identity was judged), partial link.

**Identity** (of a link verdict):
Which film a story is about. Settled when the story names one tracked film and no other.
_Avoid_: match, entity (an entity is a followed person, studio or franchise).

**News value** (of a link verdict):
Whether a story reports something new about a film's production. A story can be unmistakably
about a film and still carry none: an interview quote, a roundup, a re-report of a known beat.
_Avoid_: newsworthiness, relevance, significance (that is an event's type and confidence).

**Should publish** (of a story):
A story that is about one tracked film and carries **news value**: one that belongs in an
event. It is a property of the story, whatever any decider answered and whichever call judged
which half. An **identity link** on a story with no news value is a correct link verdict on a
story that should not publish.
_Avoid_: positive, relevant, linkable (a story about a film with no news value is linkable
on identity alone), publishable.

**Rule verdict**:
A **link verdict** reached by a deterministic rule, with no model call: a **rule link** or a
**rule rejection**. The same story and the same catalog always give the same rule verdict, and
it carries the evidence it was reached on.
_Avoid_: auto-link, auto-reject, deterministic verdict, tier (tiers belong to sources).

**Model verdict**:
A **link verdict** the model reached, in the link call. Not a **rule verdict** and not a
**classifier rejection**.
_Avoid_: LLM decision, classifier verdict.

**Pre-model step**:
Anything that runs before a model call and changes what the model sees or whether it is called:
the reject rule, the title tagger, the news-value classifier, the candidate ranker. The trained
ones run in the inference service, never in the app (NEU-3047).
_Avoid_: filter, pre-filter, preprocessing, ML step (the rule is one too).

**Classifier rejection**:
A rejection of a story by the news-value classifier, a trained **pre-model step**, with no model
call. The third decider beside the rule and the model. It is not a **rule verdict**: it is
learned, not written, and it carries a score, not evidence.
_Avoid_: rule rejection (that is `link/rule.py`'s), model verdict, news gate (a gate was a
model call the spike tried and did not adopt), auto-reject.

**Classifier health**:
The per-run share of scored stories that ended as a **classifier rejection**, stored beside
**retrieval health**. A classifier rejection is silent and final, so a share far from the
hold-out's is the only sign that the feeds or the model file have drifted. It has a soft tier
that flags the run and a hard tier that fails it, each its own setting.
_Avoid_: classifier accuracy (nothing here knows the right answer), drift alert (nothing is
sent).

**Recheck**:
The daily link run's first step since the hourly cadence (NEU-3057, ADR-0037): it puts a
**recheckable rejection** back to `pending` when retrieval now finds it a film that entered the
catalog after its verdict, so a story judged before its film existed is judged again. Never a
**classifier rejection**, a **rule rejection** by the reject rule, a cluster-stage rejection or a
link.
_Avoid_: retry (nothing failed), re-link, re-run, backfill.

**Recheckable rejection**:
A rejection the **recheck** may reopen: one the link call reached (a **model verdict** with one of
the link call's notes), or a zero-candidate rejection. Both turn on which films the catalog held
at the time, which a later film can change.
_Avoid_: soft rejection, retryable.

**Reopened story**:
A story the **recheck** put back to `pending`. Its verdict columns are cleared and the old
**link verdict** is kept in `link_reopened`, so the new verdict is written whole and the story
still says it was judged twice.
_Avoid_: re-pending, resurrected, retried story.

**Trailing window** (of link health):
The link runs a health check judges together when one run holds fewer stories than its minimum:
this run and the newest before it that did not fail, until the window holds the minimum, inside a
day. A run that reaches the minimum alone is judged alone.
_Avoid_: rolling average (the counts are summed, not averaged), lookback (that is the day it may
reach back).

**Undecided** (of a story, by the rule):
A story the rule reaches no verdict on, so the model decides it. Not a failure and not a
rejection: it is the rule declining to answer.
_Avoid_: deferred, held (a **held story** is a release-date story awaiting TMDB), pending
(that's a `link_status`), ambiguous.

**Audit sample** (of rule verdicts):
The random share of **rule rejections** a run still sends to the model once the reject side is
`on` (`LINK_RULE_AUDIT_RATE`, NEU-2957). The **rule verdict** stands; the model's answer is only
recorded, under `link_rule.audit`, so the rule keeps being compared with the model after cutover.
Its agreement over the trailing 7 days is a collapse detector: too low, and the run fails.
_Avoid_: spot check, re-verification (nothing is re-decided), shadow (that is before cutover).

**Shadow mode**:
The middle state of a `off | shadow | on` setting: a new decider runs beside the incumbent on
live traffic and records what it *would* have decided, while the incumbent still decides. It
costs nothing extra when the new decider is pure, and its records are the cutover evidence.
Two settings have had it:
- **`LINK_RULE_REJECT_MODE=shadow`** (live): the rule runs on every story with a candidate set,
  its **rule verdict** is stored in `link_rule` beside the **model verdict**, and nothing acts on
  it. The model decides every story and `link_decided_by` stays `model`. Each run writes a
  rule-verdict health row. The reject side cuts over to `on` once at least 14 consecutive daily
  runs in shadow clear the bars, with every disagreement adjudicated (rule-verdicts spec §4.9,
  ADR-0033). There is no link-side mode.
- **`LINK_RETRIEVAL_MODE=shadow`** (historical): the roster path still decided, while retrieval
  ran beside it and recorded what it would have offered. This measured recall against the
  incumbent on live traffic at full scale. The mode, the flag and the roster were all deleted
  at NEU-1004. The term survives for it because the evidence and the **retrieval probe** rows it
  produced are still read.
_Avoid_: dry run (it records, and the records are the point), dark launch, A/B test (nothing
is split: the incumbent still decides every story).

**Retrieval probe** (historical):
One shadow-mode observation: for a story the **roster linked**, where retrieval put that pick —
retrieved or not, at what rank, at what score, out of how many candidates. One row per linked
story, because a story both paths rejected is agreement with nothing to adjudicate. Its recall
rate is *not* truth on its own: the roster makes false positives, so retrieval declining to
surface one is a win that a bare percentage scores as a loss. Nothing has written one since the
cutover — there is no second opinion left to adjudicate against — but `/admin/runs` still reads
the rows for the runs that produced them.
_Avoid_: sample, trace, shadow result (too vague — health is a shadow result too).

**Retrieval health**:
The per-run retrieval rates — zero-candidate share, cap saturation, mean candidate-set size —
counted over *every* story retrieval ran over, not just the linked ones. It carries the
denominator a **retrieval probe** cannot, and it is what replaced the briefed cache-ratio
guardrail (ADR-0010).
_Avoid_: retrieval metrics (that's the offline F1 gate), recall (health says nothing about
whether the right film was found).

**Hard breach**:
A run whose zero-candidate rate exceeds the ceiling, or whose mean offered candidate set falls
under the floor, finalizing it `failed` so the daily chain aborts and the deadman is pinged —
**retrieval health**'s hard tier, and the thing that was built instead of the briefed
cache-ratio alert (ADR-0010). The ceiling catches an index that broke outright; the floor
catches a mis-set **T**, which still finds something for nearly every story (NEU-2780). Read
on every `link` run — retrieval is the only link path since NEU-1004 — and only above a
minimum story count, because a rate over a handful of stories cannot tell a collapse from a
quiet news day. It
watches a *rate*, which is exactly what a **total stage failure** refuses to do — two guards,
kept apart on purpose. Its counterpart is the **soft breach**, which watches a different rate
and does not fail anything.
_Avoid_: alert (nothing is sent; the deadman notices a ping that never came), threshold
breach (ambiguous with **T**, retrieval's score threshold), breach unqualified (there are two
tiers, and only one of them stops the chain).

**Soft breach**:
A run whose cap-saturation rate exceeds the warn threshold, flagged on the health row and
named in the run's detail line — **retrieval health**'s soft tier. It does not fail the run:
saturation is drift, and the daily chain is fail-fast. Where a **hard breach** says retrieval
has collapsed, this says **K** no longer fits the catalog — it is the signal that schedules a
retune (ADR-0010, NEU-1088). Stored per run rather than recomputed, because the threshold is a
setting that moves as the catalog grows and the question is what the run was judged by at the
time.
_Avoid_: saturation breach (the flag is about the rate, not the cap), warning (too vague — the
hard tier warns too).

### News sources

**Trade feed**:
A curated RSS/Atom source from an established entertainment outlet (e.g. Variety, Deadline):
a `news.feed` row an admin manages on the Feeds page. Every enabled feed is fetched on every
pass, and each story points at its feed (`story.feed_id`). The canonical, always-on spine of
news ingestion.
_Avoid_: source (too vague), publisher (that's the **Outlet**, below).

**Outlet**:
The real publisher behind a story, which is its feed: a story's outlet label is its `source`
(the feed's name) and its link is its own `url`.
_Avoid_: publisher, site.

### Story lifecycle

**Story**:
A single ingested news item (unique by URL). Carries a `link_status` of `pending`, `linked`,
or `rejected`.
_Avoid_: article, item, post.

**Event**:
A cluster of stories about the same real-world development for a film. What the tracker
summarizes and displays.
_Avoid_: cluster (that's the act of forming an event), group.

**Beat**:
The real-world development itself — a role filled, a date moved, a shoot wrapping. An
**Event** is the *record* of a beat, and that split is what **Split beat** and **Over-merge**
turn on: one beat recorded as two events, versus two beats recorded as one. `event_type`
classifies a beat, so "the day's beats" for a (film, day) row means that row's distinct
`event_types`. The frontend leans on the same sense — `eventTypeLabel`'s doc comment calls
`event_type` "an event's beat" — which is what makes the feed's per-beat badges (NEU-1212) a
rendering of this term rather than a new one.
_Avoid_: development, item, happening.

**Attach**:
Adding a newly linked story to an event that *already exists*, rather than forming a new one
— a beat already logged gaining another report of itself. The counterpart to forming an
event. A story attaches to exactly one event, and attaching never re-alerts: a second outlet
reporting the same casting is the same card, so an entity follower hears it once (EF-13).
_Avoid_: merge (that's the defect below), append, link (that's the story→film step).

**Split beat**:
One real development recorded as two or more events, because stories that report it failed
to reach the same event. Shows up as duplicate entries in a film's timeline: untidy, but no
information is lost.
_Avoid_: duplicate event, fragmentation.

**Over-merge**:
Two genuinely distinct developments recorded as a single event. The more serious failure of
the pair — the swallowed beat disappears from the timeline entirely, so information is lost
rather than merely repeated.
_Avoid_: false merge, collision.

### Release-date events

**Release-date event**:
An event recording that a film's release date became known or moved. It is grounded in
**TMDB state**, not in a story's wording: it may exist only when TMDB's own release date has
actually changed (a first date being assigned counts as a change from "none"). A story is the
*trigger and the colour* for a release-date event — never the source of truth for the date. A
date that had already passed on the day it was observed is not news and forms no event, in any
market or bucket (NEU-1532): on a film that has opened, that is what separates TMDB catching up
on a theatrical date from a home-release date still to come.
_Avoid_: date announcement, release news.

**Corroboration**:
Confirmation, from TMDB's release-date change history, that a claimed release-date change is
real. A release-date story is *corroborated* when TMDB records a matching change to the film's
primary release date within the **corroboration window** (a small number of days). Only
corroborated stories may form a release-date event.
_Avoid_: verification, confirmation (too generic).

**Restatement**:
A story that merely repeats the film's already-known release date rather than reporting a
change. Restatements never form a release-date event; they are the classic false-positive this
model exists to suppress.
_Avoid_: mention, recap.

**Held story**:
A release-date story that claims a date TMDB has not yet caught up to. Rather than being
rejected, it is *held* — left unlinked-to-any-event and re-evaluated on later runs — until TMDB
corroborates the change or the corroboration window lapses, at which point it is dropped as
**uncorroborated**. Holding exists because the trades usually break a date move before
community-edited TMDB reflects it.
_Avoid_: pending (that's a `link_status`), queued, deferred.

**Primary release date**:
TMDB's single scalar `release_date` for a film — the only date this model gates on. Per-country
/ per-type dates (the `film_release_date` table) are explicitly out of scope: a regional-only
move that leaves the primary date untouched does not form a release-date event.
_Avoid_: regional date, theatrical date (those are the out-of-scope per-country values).

**Primary region**:
The one region the product serves — the United States (ADR-0024). Every release surface is
scoped to it: it is the region always in the displayable set whatever a film's origin, the
*only* region the home release is in scope for, the region the calendar, the iCal feed and the
digest slate list, and the region the provider poll reads. The film page's origin-country
theatrical rows are the one named exception: a film's opening in its own market belongs to the
film's record, and the **headline release** may lead with it, but no calendar carries it. On
the web, both calendars, the iCal feed, the slate and the settings copy each say so once.
_Avoid_: home region (collides with the home release), default region (implies others exist),
locale (that is formatting, not scope), US market (names the value, defines nothing).

**Governing release date**:
Per subject `(iso_3166_1, release_type)`, the earliest displayable `catalog.film_release_date`
row — `min(release_date)` over the current rows for that subject. It is the single value both
the movie page and the release calendar list (collapsed to one line per subject), and the value
a release-date event tracks: a card fires only when a changed date becomes the governing date
and that new governing date was not already present in the previous set (NEU-1206). The calendar,
being upcoming-only, excludes a category whose governing date is past rather than falling
through to a later date. It is the per-subject analogue of the **primary release date**, which
is country- and type-agnostic; the two must not be conflated.
_Avoid_: primary release date (TMDB's scalar, country-agnostic), earliest release (too vague).

**Headline release**:
The one release a film *row* leads with when a surface has room for a single date. It is a
choice among the film's **governing release dates**, not a new date: the earliest *upcoming* one
across the film's displayable subjects; failing that, the most recent *past* one (the film is
out); failing that, the **primary release date**, carried with a marker so the reader knows it is
unconfirmed rather than a date this site would list. It names its **kind** (upcoming / released /
primary) and, for the two displayable kinds, the subject (country, bucket) it came from. The
follows page and entity-page rows show it today (NEU-1397); timeline and iCal rows are expected
to. A film with no displayable row and no primary date has none.
_Avoid_: next release date (wrong for a released film), release date (ambiguous between the
primary scalar and the per-row TMDB value), US date (origin-country dates qualify too).

**Opening**:
The day a film first reaches theaters for this site's readers: its earliest US theatrical date,
limited or wide, or, for a film with no US one, the earliest in a country of its own. A premiere is
not an opening, and neither is a digital, disc or TV date. It decides when a film's stage reads
Released: not before its opening, and always from that day on, unless the film is canceled. A film
with no opening keeps the stage TMDB's status gives it. The day is counted in US Eastern time.
Unlike the **headline release** it is always the *first* date, never the next one.
_Avoid_: release (covers home and premiere dates too), premiere, US release date (an own-country
date can be the opening).

**Film stage**:
How far along a film is, as one of five: **In development**, **Shooting**, **Wrapped**, **Released**
or **Canceled**. The first four are steps in order. Canceled is not a step: it replaces them. The
stage comes from TMDB's status and the film's **opening** alone, never from news, so an update can
say something the stage does not show yet. In development covers everything before the shoot,
whether TMDB calls the film rumored or planned, and any film whose status is unknown. "Announced"
is a kind of update, not a stage.
_Avoid_: stage on its own (that is the pipeline **stage**), status (TMDB's stored word, which the
stage is worked out from), announced, rumored or planned as a stage.

**Slip**:
A release-date move whose new date is strictly later than the previous one, judged per
`(region, bucket)` clause — never per card, since one observation can slip US wide while
moving US digital earlier. It is the standout beat of a **digest** and it is flagged
in the deterministic body itself ("release date slipped from … to …" against "moved from … to
…" for an earlier date), because the mail renders that body verbatim and a second
derivation in the mail would drift from the card (NEU-1403). A first date for a market is
never a slip: it has nothing to be later than.
_Avoid_: delay (fine in prose, not the term), pushed back, postponed, moved (that is the
direction-neutral verb the copy reserves for an earlier date).

**Title parenthetical**:
The bracketed run after a film's title on a public surface. Composed of up to three elements —
**production countries**, director (prefixed `Dir: `), and release year — in that order, joined with
`", "`, with absent elements contributing nothing rather than an empty slot. Multi-value elements
join with `"/"`, never a comma, so the comma always means "next element" (NEU-1215). Its shape is
per-surface and deliberately so: the feed row carries all three, while the film page carries the
year alone because the director is already listed in a labelled row beside its poster (NEU-3071). An
entity page carries all three too, on every film row and on the film title above each Recent
activity card (NEU-3050): it names the films the feed names, so it names them the
same way. That includes `Dir: ` on that director's own person page, as on the timeline's **entity
row**. It is no longer the *year* parenthetical, though `catalog.release_grade` and
`ingest.sweep.field_events` still describe the **primary release date** that way — accurately, since
the year element is that column's whole remaining surface.
_Avoid_: year parenthetical (only true of the film page), title suffix, byline.

### Undated film discovery

**Sweep**:
The scheduled pass that discovers and maintains films TMDB's dated `/discover/movie` roster
cannot reach. It runs as its own `ingest_run.kind` on its own schedule slot, 07:30 UTC, ahead
of the daily pipeline — deliberately *not* a stage in it, because the daily chain is
fail-fast and a ~45-minute TMDB pass would take feeds, link and synthesize down with it. It has
**four** phases and needs all of them: **enumerate** (find candidates two ways: walk seed
people's credits for undated films, on a staggered weekly cadence, and diff TMDB's daily movie
export for the films it created since the day before; ADR-0013 as amended 2026-12-01),
**refresh** (re-fetch every active film discover did not touch), **events** (card
the field changes refreshing produced), and **credits** (card the attachments it produced).
Dropping the refresh phase is the project's quietest failure mode — undated films sit outside
the discover window, so without it they are never re-read, never upserted, and no
catalog-sourced event ever fires. Running the two carding phases last, in the same pass, is what
makes a change TMDB published today a card today; running the whole sweep ahead of the daily
chain is what puts that card in front of `link` rather than behind it. The two card from
different tables and fail independently, so they count separately on `/admin/runs`.
_Avoid_: crawl, scan, discovery run (that's the enumerate phase alone), Path B job.

**Missing** (of a film or a person):
TMDB answers 404 for its id — the entry has been deleted or merged upstream. Deliberately not a
*failure*: a failure is a reason to worry about TMDB and counts toward the sweep's
consecutive-failure abort, whereas missing is terminal and counts toward nothing, because no
retry brings a deleted record back. Conflating the two is what aborted the 2026-08-11 sweep —
eleven missing films, sorted to the head of a stalest-first queue, read as an outage. The two
are counted separately on `/admin/runs` for the same reason: a climbing *missing* count is
catalog hygiene, a climbing *failed* count is an incident.
_Avoid_: deleted, dead, gone, orphaned (that's an `ingest_run` left `running`).

**Tombstone**:
The `tmdb_missing_at` stamp that records a film or person as **missing**, and takes it off the
work the sweep does every pass. Not a deletion and not a retirement: a tombstoned film keeps its
page, its events and its linked stories — films are never deleted (spec §4.4) — and a tombstone
is only ever a statement about *TMDB's* record, never about the production. Never a one-way
door, on the same argument §4.5 makes about dormancy: a film's tombstone expires onto the
reduced `SWEEP_DORMANT_REFRESH_DAYS` cadence so a restored entry can be found again, and a
person's is cleared by the ordinary person upsert the next time any film names them.
_Avoid_: soft delete, archive, blacklist, dead flag.

**Seed person**:
Someone whose credits the sweep enumerates: anyone holding a **seed-grade** credit — director,
writer (`Writer`/`Screenplay`), or top-5 billed cast — on an **active, non-dormant** film, plus
every live person some user follows (D-50 as widened by EF-2), whose non-seed credits reach
candidates under the `followed` **tranche**. 7,519
of them at a 1,435-film catalog. Producers are deliberately not seed-grade: an EP credit travels
far and says little about whether a project is real. The set is *self-expanding* — admitting a
film contributes its own credits back as seeds — and **dormancy** is what bounds it, so a
project that goes nowhere stops paying for its own people.
_Avoid_: tracked person, watched person, followed talent.

**Credits snapshot**:
What the **enumerate** phase keeps of one seed person's filmography: the undated credits TMDB
returned for them, and when it was asked. It serves two purposes. It makes the phase
resumable: a rerun inside `SWEEP_ENUMERATE_REUSE_HOURS` (under a day) reuses everyone the dead
run asked, so a run ended partway through loses the minutes since its last request, not the
hours before it. And it is the **staggered weekly walk**'s record of when each person was last
asked (NEU-2704). Every person has a walk day in a `SWEEP_ENUMERATE_REWALK_DAYS` cycle (7),
spread so a seventh of the people come due each day. A person is asked again on their walk
day, or once their snapshot is older than the whole cycle; a person with no snapshot, a new
seed or a new follow, is asked the day they appear. Every other day their snapshot stands in
for them, so the day's candidates are still reached through everyone. A snapshot belongs to
the person, not to a run, and no run adopts another's.
_Avoid_: cache (it is the weekly walk's answer of record, not a speed-up a stale read could
skip), checkpoint (that implies one run's position), credit history (that's the ledger of a
film's credits over time).

**Tranche**:
One admission flag per way a candidate can be reached — `SWEEP_ADMIT_DIRECTORS`,
`SWEEP_ADMIT_WRITERS`, `SWEEP_ADMIT_CAST`, and `SWEEP_ADMIT_FOLLOWED` for a non-seed credit
held by a person somebody follows (D-50, EF-2) — opened one at a time so a precision drop names the grade that caused it
rather than arriving as one undifferentiated jump. They sit under the master `SWEEP_ENABLED`,
which is kept separate on purpose: the master is the rollback, the tranches are the ramp, and a
sweep that enumerates and reports while admitting nothing is the state where all four are off.
Admission is per **film**, not per credit — one open tranche among the grades that reached a
candidate is enough.
_Avoid_: phase (that's enumerate/refresh/events/credits), stage, wave, cohort.

**Corroboration threshold**:
How many **distinct seed people** must reach an undated film before it may be admitted
(`SWEEP_CORROBORATION_THRESHOLD`). Distinct *people*, not credits — someone who both wrote and
directed a film corroborates it once. It is the third clause of the admission bar, alongside
status and seed-grade role, and it is the dial between the two things one director attachment
can be: the earliest signal the product sells, and a speculative TMDB entry. Not to be confused
with the **corroboration window**, which is about release-date stories agreeing with TMDB's
change history — same word, unrelated mechanism.
_Avoid_: confidence threshold, minimum seeds, corroboration window (that's the other one).

**Recorded grade**:
Which credit changes the credit history writes down (D-49, EF-2): every **seed-grade** credit,
plus every credit of a person somebody follows, and — the one exception to "first observation
is a baseline" — the credits, studio rows and collection a followed entity already holds on a
film the moment it is first observed (EF-4). Seed grade is a property of the credit; recorded
grade is seed grade *or* a property of who is watching. Both sides of a film's diff are judged
by the same rule at the same moment, so a new follow never fabricates an attachment. One row
falls outside the rule (NEU-3078): a cast member the history already names who leaves the cast
from below the top five, after a **billing move** took them out of it, gets a `removed` row for
the exit, so a real departure after a slip can still be told.
_Avoid_: followed grade, tracked credit, widened seed grade (seed grade does not widen).

**Seed grade**:
The role classes that both qualify a person as a seed *and* qualify a candidate film for
admission. It is checked twice, on purpose: once on the person (do we follow them at all) and
once on their role **on the candidate film** — without the second check a "Special Thanks"
credit would drag in someone's short film.
_Avoid_: role tier, credit weight, billing.

**Catalog-sourced event**:
An event created by a change in TMDB's own data — a release date assigned or moved, a status
transition, a credit attached — with **no story behind it**. It carries a deterministic
`EventSummary` (a template, never a model call: `model` is the sentinel `"deterministic"`).
On every surface its type picks its **update group** (Film updates, Cast and crew changes, Studio
and franchise changes), and the group's **trust note** says how far to rely on it (NEU-3082). A
**follower-only** one is on neither the feed nor the film page. Confidence follows the field: a release-date or
status change is `confirmed`, because ADR-0002 already makes TMDB the system of record for its
own scalar fields, while a credit — which any editor can add — sits below a trade-sourced beat.
Confirmed does not mean immediate: a production start waits out **quarantine** (NEU-3077).
When a trade story later clusters onto it, the LLM summary supersedes the deterministic one and
real sources appear — the card upgrades in place. It exists because story supply is fixed at 8
trade feeds while the catalog is about to multiply: without it, most admitted films would be
permanently blank pages.
_Avoid_: synthetic event, system event, auto event, TMDB event (that's the source, not the kind).

**Credit attachment event**:
The catalog-sourced card raised when a seed-grade credit crosses into a film's credit set —
`crew_attached` for a director or writer, the existing `casting` for top-5 billed cast, both at
`rumored`. Keyed on the **observation**, not the person: every attachment sharing one
`changed_at` cards once, so a whole top-billed cast arriving between two ingests is one card
naming all of them rather than five. `crew_attached` is a new type and has to be registered
wherever the vocabulary is enumerated (`ck_event_type`, the arc's `_EVENT_STAGE`, the cluster's
`_STALE_EVENT_TYPES`) or it silently ranks below everything; it is deliberately *not* hidden,
because a director attaching to a film no trade has written about is the beat the whole expansion
exists for. A re-attachment after a **credit detachment event** is carded rather than suppressed
— the suppression check is removal-aware, so a person whose latest card is a removal re-enters
the timeline on the next attachment. It is held by **quarantine** before it cards at all
(`SWEEP_CREDIT_QUARANTINE_HOURS`, NEU-1368): the attachment-side mirror of the forward-dwell
gate on the detachment event, and the reason a reverted edit now publishes nothing rather than
publishing and being superseded. A cast **billing move** into the top five is not one: a rise
cards only for somebody who joined the cast after the film was first observed, read from the
TMDB credit id's creation time with 48 hours' allowance for TMDB's caching (NEU-3078). It cards anyway for an admission (EF-4), and for
somebody whose latest card is a departure.
_Avoid_: casting event (that is one of the two types, not the pair), crew change, credit diff
(that is the history row it reads).

**Credit detachment event**:
The catalog-sourced card raised when a seed-grade credit leaves a film's credit set, at
`rumored`. It comes in two types that mirror the attachment pair: `cast_removed` for a cast
credit and `crew_removed` for a director, writer or other crew credit (NEU-1518). Until
then it was one type, `credit_removed`, for every role; the split exists
because the feed then filed cast and crew under separate headings, and one card covering both
roles had nowhere to go. Both are now in one **update group**, Cast and crew changes, beside the
attachment they correct. A detachment is the
correction half of the credit-attachment beat: a brief attachment that TMDB later retracts would
otherwise live uncorrected forever, and a future notification system needs a removal event to
tell a user the attachment they were told about is gone. It is gated on a **prior visible
attachment card** of the matching role class (`casting` for `cast_removed`, `crew_attached` for
`crew_removed`; any provenance, `occurred_at` before the
detachment): a first-observation baseline credit that was never carded has no published beat to
correct, so its departure emits no card. The gate reads the person's *latest* card of the pair
before the detachment, which must be the attachment, so leaving, returning below the top five
and leaving again is one departure (NEU-3078). A `cast_removed` card names only somebody out of
the cast at any billing: a slip out of the top five is a **billing move**, not a departure. A
removal row with a later removal row for the same credit is skipped, so a slip followed by the
exit cards once, dated by the exit. **Forward-dwell gate (NEU-1205):** a removal also cards
only if the person does *not* re-attach within `SWEEP_CREDIT_DWELL_DAYS` (default 3, 0 disables)
*after* it, so a **credit oscillation** flap (removed then rapidly re-added) is suppressed rather
than carded as a real departure; the removal is held until it is ≥ N days old so the forward
re-attach window is fully observed. The forward gate reads raw `catalog.film_credit_change` (not
`news.event`), because the flap's re-attachment is itself suppressed by removal-aware suppression
and so is never carded; it is scoped to the same seed-grade role so a cast→director move is two
events, not a flap. Like attachments it is keyed on the observation — one card per `(film, changed_at,
role class)`, every person of that class in one body — and it sits beside the attachment card (which
stays visible) under Cast and crew changes, so the later "no longer listed" card *is*
the correction. Both removal types are deliberately unmapped in `_EVENT_STAGE` (a removal is not
forward progress and should not headline a day) and excluded from the LLM and story-dedup
vocabularies: the model cannot emit them, and a trade "X exits" story does not yet attach to
them. Reverses the original ADR-0014 decision that detachments were "recorded as history but never
carded" — NEU-1201's separate catalog section (since replaced by the **update groups**; it did
not exist when that decision was made) made the clutter concern moot.
_Avoid_: crew detached, cast departed (the on-screen labels are **Cast departure** / **Crew
departure**; in code use the type names), `credit_removed` (the retired single type; existing
cards were retyped or split by the migration), credit removal (too generic — a release date disappearing is also a
removal, and is out of scope), retraction, cancellation (those are about the *film*, not a
person).

**Credit oscillation** (of a TMDB credit):
A seed-grade credit flapping on and off a film over a few days — added → removed → added →
removed — typically an anonymous TMDB edit being reverted. Each flap used to card 1:1 under
NEU-1200, producing a join+depart chain per cycle. It is dampened by the **forward-dwell gate**
on the credit detachment event: a removal followed by a re-attachment within
`SWEEP_CREDIT_DWELL_DAYS` is suppressed (a flap), while a removal with no re-attachment cards
(a real departure). The discriminator is *forward* re-attachment, not *backward* dwell: a flap
and a real brief departure both have short backward dwell, so a backward gate would suppress
mostly real departures and re-create the stale-attachment bug. A held flap that ends in `removed`
still cards a real final departure later; one that ends in `added` self-corrects (the re-attachment
is suppressed by removal-aware suppression during the hold). The transient ≤N-day hold window is
the one cost — the latest *carded* event is briefly "attached" while TMDB says "removed" — bounded
and self-correcting. On both the feed and the film page it sits under Cast and crew changes, whose
**trust note** says it is not verified, and after In the news.
_Avoid_: flicker, churn (too vague — a credit changing departments is churn but not a flap),
vandalism (that is the *cause*, not the observable pattern), bounce.

**Billing move**:
A cast member changing position in a film's billing while staying in its cast. It is a **slip**
when it takes them out of the top five and a **rise** when it brings them in. Because **seed grade**
for cast is top-five billing, the credit history records both, as a removal and an addition, but
neither says that anyone left or joined. A slip is never news (NEU-3078). A rise is news only for
somebody who joined the cast after the film was first observed, and whom nothing has announced yet.
One real change commonly causes a billing move by somebody else: a new third-billed name pushes the
fifth out of the top five.
_Avoid_: credit removal or departure (nobody left), demotion (a retired name for how a feed section read),
**credit oscillation** (that is one credit really coming and going), reorder.

**Double-carding**:
The failure mode where the story path and the catalog path both raise an event for one TMDB
change. They are independent by design — a story-triggered release-date event still needs
corroboration, a catalog-triggered one fires from the change alone — but they read the *same*
`film_field_change` row, so each has to check for the other's card — one rule read from opposite
ends, which is why the two checks have to move together. For a date move both sides work off the
**corroboration window**: the catalog path skips a change already covered by a *story*-borne
release-date event inside it, and the story path attaches to the most recent *catalog* event
inside it. A catalog card is matched at exactly its own change's timestamp, so a date that moves
twice in a week still gets two cards. Production milestones are matched on type alone: a film
enters production once, so a story running a month behind TMDB's status flip still belongs on
the existing card. Credits are matched on neither: the question is always **who**, answered by
`Event.subject_key` on both sides — the catalog path suppresses a person a card already names,
and a story naming someone a credit event carded joins that card rather than being dropped as a
restatement of it. A story about a director attaching comes back classified `casting`, because
the LLM has no `crew_attached` in its vocabulary, so the story side searches both credit types.
_Avoid_: duplicate event (too generic — a dedup within one path is also that), double-posting.

**Day-grouped events** (of a film page):
The film detail response groups a film's events into per-day `DayGroup` entries, each with `news_events` and `tmdb_events` — split by the same `EXISTS(event_story)` predicate the grouped feed uses (`_has_story()`). A `catalog`-provenance event that later gains a linked story migrates to `news_events`; this is the same contract as `news_backed` on `FeedDayItem`. The TMDB section is **rendered expanded on both surfaces** (NEU-1467, reversing NEU-1208's collapsed titles-only feed rows): `news_backed=false` feed items ship their catalog events like news items do, with empty `sources`, and a group with no items is not rendered at all. The row's `event_types` badges (NEU-1212) survive only as a fallback for a row that arrives with no events. On the feed `news_events` are In the news, and each of `tmdb_events` is in the **update group** its type picks (NEU-3082). The film page does not draw the days or the split: it joins them into one list of **update rows**, and the split only picks each row's source (NEU-3085). The film page is an **event log**, not a publication log: day groups are keyed by `Event.occurred_at` (when the change happened), and within each day events order by `occurred_at ASC, created_at ASC, id ASC` (NEU-1204). This diverges from the grouped feed, which keys day groups on `created_at` because the feed is a publication log (ADR-0016); the same event can therefore have different dates on the two surfaces, by design. Since NEU-3085 an entity page's Recent activity is an event log too.
_Avoid_: in-the-news section (that's `news_events`), TMDB section (that's `tmdb_events`), two-timeline display, split events.

**News-backed** (of a film-day):
The property the daily feed sections on: at least one of a film's visible events on that day has
a linked story, i.e. an outlet reported some part of the day's activity. Derived from
`EXISTS(event_story)` and pointedly **not** from `Event.provenance` — provenance is where an
event was *born* and is never mutated when a story attaches, so reading it would leave a
TMDB-carded beat that Variety later covered filed under TMDB forever, which is the promotion
this exists to expose. Classified by **any**, because the grouped feed's row is one (film, day):
a film-day with one Variety story and four TMDB changes is one row in the news-backed section
counting five, never the same film listed twice under one date heading. So `event_count` and
`top_event_type` stay computed over *all* of the film-day's events — the section answers "is
there reporting behind this film's activity today", not "is every item here reported".
An entity page's **Recent activity** lists cards, not film-days, so there the same property is
of one card (`EntityEventOut.news_backed`): that card has a linked story, so its **update row**
names outlets and not a **trust note**.
_Avoid_: story-sourced (that is one event's provenance, not a day's rollup), sourced, reported.

**First observation**:
The first time the sweep reads a newly admitted film's credits. It is recorded as a **baseline
and emits no events** — a hard rule of the credit-history contract rather than something left to
fall out of the implementation — **except for entities somebody follows at that moment** (EF-4,
NEU-1436), whose credits, production-company rows and collection are recorded as
**attachments**. `catalog.film_field_change` gets the same protection by accident (it is a
`BEFORE UPDATE` trigger, so inserts write no history), and the credit history is being built
from scratch, where the accident does not repeat — which is also why the followed-franchise
exception has to write that trigger's row for itself. Without the rule, admitting 3,000 films
would emit tens of thousands of false "attached to direct" events on day one; without the
exception, the one attachment a follow was made for would be the one that never cards.
_Avoid_: initial sync, backfill, seeding (that's the person set).

**Dormant**:
An undated film that has been quiet for N days — no `film_field_change` row *and* no linked
story. Dormant films leave `active_film_clause`, and with it the candidate retrieval index and
the seed-person query; they keep their page, their events, and a
**reduced-cadence refresh**. That last part is not a concession: detecting the change that
revives a film requires re-fetching it, so a dormancy that stopped the refresh would be a
one-way door. It is also the only way back: a dormant film is not in the index, so no story can
be linked to it, and the predicate's "or a linked story" never fires for one (NEU-1118).
Keyed on **quiescence**, never on age — a film can be real and quiet for a year.
Dormancy is load-bearing for two separate cost curves at once, which is why N is measured
rather than picked.
_Avoid_: inactive (that's `active_film_clause`'s whole predicate), stale, archived, retired,
abandoned.

**Reachable**:
Whether the dated `/discover/movie` roster can see a film at all. Unreachable films — undated
ones, and dated ones sitting below the popularity floor where discover stops paging — are the
sweep's refresh set, identified by `film.updated_at` predating the last `tmdb` run. Scoping the
refresh on reachability rather than on datedness is what closes the **promotion gap**: a film
that finally gets a date but stays under the floor would otherwise fall out of the sweep without
ever falling into discover, and freeze permanently.
_Avoid_: in-window, discoverable, indexed.

**In play**:
A film that has neither released nor been called off — `active_film_clause` without its
dormancy term (`in_play_clause`). Three callers ask it: the sweep's refresh phase, which spans
**both** sides of dormancy and so cannot ask the composed question; the video poll, which reads
only in-play films because a trailer for a film that has opened is not news (NEU-1532); and the
release-date pass, which reads exactly the films that are *not* in play, because an upcoming
home-release date is the one beat an opened film still owes. Everywhere the working set is
being *spent* — the retrieval index, the seed-person query — the word
is **active**, and dormancy is part of what it means.
_Avoid_: active (that's the composed predicate), live, current, open.

**Discover watermark**:
The start of the last **finished** `tmdb` run, the timestamp the refresh set is cut against: a
film whose `updated_at` predates it is one discover did not reach. Finished, not succeeded, and
the difference is load-bearing — the refresh writes, so its own upserts lift a film past the
watermark that selected it. Pinned to the last *success*, a `tmdb` stage that stays broken
freezes the watermark, one sweep pass carries the whole catalog over it, and every later pass
selects nothing at all.
_Avoid_: cutoff, high-water mark, last sync, refresh cursor.

### Claims and publication

**Quarantine**:
The hold between a credit change being *observed* in TMDB and the beat being *published* as an
event. A credit that is added and reverted inside the window was never true, and publishes
nothing; one that survives the window cards once, at the end of it. It generalises the
**forward-dwell gate** (which holds removals) to attachments, and it exists to suppress edits
that were never true — vandalism, misfiles — **not** real-world churn: an actor genuinely joining
in March and leaving in June is two beats and both publish. It is keyed in time, from the
observation, and its length is set from the survival curve of real changes, not guessed. The
live cast list is never held: **state mirrors TMDB immediately**; only *events* wait.
Implemented for attachments as `SWEEP_CREDIT_QUARANTINE_HOURS` (default 72, 0 disables) in the
sweep's credit phase (NEU-1368): an `added` row is eligible only once the window has passed
**and** the credit is still in `catalog.film_credit` under the same seed-grade role. Nothing is
written while a row is held — there is no `pending` state anywhere, the rolling
`SWEEP_EVENT_LOOKBACK_DAYS` window *is* the queue, which is why the hold must fit inside it *with
room for the pass that observes it* (refused at boot by `validate_sweep_configuration`, NEU-1401).
The configured number is the **nominal window**; the **effective hold** is how long a row is
actually held, up to 48h longer, because eligibility is only ever checked at a sweep pass and a row
that becomes eligible just after one waits for the next. The ceiling is therefore the window minus 48h
— 120h at the default 7 days. Held rows are counted as **held** on the
sweep detail line, apart from carded and already-carded. It is followed by the **sanity
holds** (NEU-1370), which judge the person rather than the clock and do leave a row.

It is also **the wait before a story card confirms** (EF-10). A card a trade broke ahead of the
catalog publishes at once and is a rumor; the change row TMDB later writes is stamped with it
immediately, and only once that row has cleared this same window — and the attachment is still
standing — does the card become `confirmed`. One setting, one meaning, for all three kinds: the
question is always "has this survived long enough to be believed".
It also holds **one status change**, a film's move to `In Production` (NEU-3077), because TMDB often
takes that one back. It publishes "Shooting has started" only if the move is still the film's latest
status change when the window ends. Wraps and cancellations are rarely undone and are not held, and a
move back from `Post Production` or `Released` is a correction that never publishes as a start.
Held starts are counted as **held** in the detail line's `events` clause, in the sweep's field
phase rather than its credit phase.
_Avoid_: delay, embargo, dwell (that is the removal-specific gate), review (nobody reviews it),
moderation.

**Sanity hold**:
A credit attachment the sweep withholds from carding because of something about the *person*
rather than the clock — the check **quarantine** cannot make. Three reasons, and they are the
closed set `ingest.credit_hold.reason` enforces: `burst` (this person has ≥
`SWEEP_SANITY_MAX_FILMS_PER_DAY` still-attached seed-grade credits observed on one UTC day),
`deceased` (the credit lands more than `SWEEP_SANITY_POSTHUMOUS_YEARS` after a recorded
`deathday`), and `implausible_age` (the person is under `SWEEP_SANITY_MIN_AGE_YEARS` at the
observation). It **holds, never discards**: a hold that turns out to be real still publishes.
A row is *open* while `released_at IS NULL` and the backlog reads past it; it ends `cleared`
(the condition lifted — only `burst` can, and its survivors card on that same pass),
`manual` (an admin released it, and no check may hold that change again), or `expired` (the
change aged out of `SWEEP_EVENT_LOOKBACK_DAYS`, so nothing cards). Birth and death dates are
fetched from `/person/{id}` **lazily, once per person**, and
`catalog.person.details_observed_at` is what makes it once. This hold was the first consumer
and asks only for people about to be carded; **resolution** is the second (NEU-1400), and asks
for the candidates whose name a story matched, whether they ever card or not.
**The `burst` hold reason is not the glossary's Burst below.** They are different concepts
that the spec gives the same word: a *burst hold* is one person across many films in a day
(vandalism), while a **Burst** is many credits on *one* film collapsed into one card (D-7).
The first withholds cards; the second shapes them. Say "burst hold" when you mean the reason.
_Avoid_: quarantine (that is the time-keyed gate this sits after), block, reject, flag,
suppress (that is per-person removal-aware suppression), ban.

**Burst**:
Every credit attachment for one film and one event type that a single **sweep** pass cards
together. **Quarantine** releases a film's credits when their holds expire, not when they were
observed, so a whole top-billed cast that arrived over four days comes off hold in one pass and
is *one* beat: one card naming everyone, dated at the latest change it names, its people read in
billing order (`credit_order`). The grouping key is `(film, event type, pass)` — the pass, not
the observation, which is what makes it a burst rather than a day's worth of cards. Crew and cast
never share one: `casting` and `crew_attached` are separate beats. Detachments are never
collapsed this way — they pass through no quarantine, so they stay one card per observation.
_Avoid_: batch (nothing is queued), digest (that is a delivery format), roll-up, merge.

**Publication** (of an event):
The moment an event becomes visible in the app — `created_at`, the axis every feed surface and
every notification keys on (ADR-0016). Distinct from when the change *occurred*
(`occurred_at`, the first-detection time), which is stored on every event and shown on detail
views but never orders a feed: an event released from quarantine and sorted by its occurrence
would land below a returning reader's watermark and never be seen.
_Avoid_: detection (that's the other axis), creation (the row may predate visibility).

**Superseded** (of an event):
A published event whose beat a later published event has corrected — a casting card after the
credit's removal has carded. It stays exactly where it was published, marked, and linked to its
correction; it is never hidden and never deleted, because a silent deletion is
indistinguishable to the reader from nothing having happened. Supersession is a status on the
*original*; the correction is an ordinary event in its own right. Where the correction is
**follower-only**, the mark stays and the link goes, because the film page does not show it.
A **company swap**'s event corrects the departing studio's earlier one and is never superseded
itself, because it is also the record that the old studio left.
_Avoid_: retracted (the world retracted the credit; the event is superseded), hidden, deleted,
withdrawn, cancelled.

**Follower-only** (of an event):
A studio or franchise change that no trade has reported: a card saying a company or a collection
joined or left a film, or that one company replaced another, with no linked story (NEU-3066). It
reaches the followers of that studio or franchise, and that entity's own page, and nobody else: not
the feed, not the film page, not someone who follows only the film. It stops
being follower-only the moment a story joins it, and then shows everywhere under its original
**publication** day. Credits and a cancellation are never follower-only.
_Avoid_: hidden (its followers see it), private, unreported (most unreported cards are shown to
everyone), studio-only (franchises follow the same rule).

**Tier-A source**:
A **trade feed**, which is every source of stories: each one comes from a feed an admin
enabled. The term is kept only to say why a story may card a beat on its own — and then only
when the story's person **resolution** cleared threshold — while a TMDB-only change never does:
it may publish to the feed after quarantine, as unconfirmed, but it is evidence, not
confirmation. A Tier-A story matching a credit in
quarantine releases it immediately and merges into the news event rather than surfacing later
as a stale duplicate.
_Avoid_: trusted, verified source, primary source.

### Person resolution

**Resolution**:
Linking a name as written in a story to a `catalog.person` — or deciding that it cannot be. Three
stages, and only the first is probabilistic: **extraction** (the model emits names and relations,
never ids — any id a model emits is a plausible, well-formed, wrong integer), **candidate
generation** (deterministic: search, the film's current credits, the film's recent change
stream), and **scoring** (deterministic features, with a closed-set model tiebreak only inside the
narrow ambiguous band). A resolved person's confidence can never exceed the confidence of the
story→film link it was derived within.
_Avoid_: entity linking (that is the story→film **link** stage), matching, disambiguation (that
is only the tiebreak).

**Unlinked** (of a person mention):
A resolution outcome: no candidate cleared threshold. An unlinked mention may still appear in
the general feed, but it **never** reaches a follower's timeline or digest — the failure mode is pinging
someone about the wrong Chris Evans. Distinct from **not in TMDB**: a first-time director or
unknown actor legitimately has no person record, and the resolver may say so rather than being
forced into a wrong match.
_Avoid_: unresolved (ambiguous with "not yet run"), unknown, rejected.

**Resolution cache**:
The remembered answer for `(source domain, name as written)`. Trades recycle phrasing, so most
lookups after the first month are hits; it is what keeps resolution's model spend flat.
_Avoid_: alias table, name index.

### Follows, timeline and delivery

**Follow**:
A user's standing interest in an entity — a **person**, a **studio**, a **franchise**, or a
**title** — and the only thing a user maintains. It is binary: on or off, no tiers (EF-1,
ADR-0019). What it delivers depends on the kind. A **title** follow delivers every published
beat on that film except the **follower-only** ones. A person, studio or franchise follow
delivers that entity's **attachment** stream — the cards in which it joins or leaves a film — and the film's cancellation, and
nothing else about those films (EF-3). Its point is still that the user hears about a film
they had never heard of, because someone they follow just signed on to it; from there they
follow the film.
_Avoid_: subscription (that is billing), watchlist item, coverage (retired), track, favorite.

**Follow limit**:
How many follows a **free account** may hold **live**: 5, counted across all four kinds together.
A free account at the limit cannot add a follow until it holds fewer, or becomes **entitled**. An
entitled account has no limit.
_Avoid_: cap, quota, allowance, slots.

**Live follow** / **dormant follow**:
A follow is live when it delivers and dormant when the account keeps it but it delivers nothing:
no cards on My feed, no lines in the digest, no dates on the account's calendar. Every follow of
an **entitled** account is live. A **free account**'s live follows are the **follow limit**'s
worth it most recently followed or made live, and the rest are dormant. Nothing is stored to say
which: it follows from the account and the order of its follows, so it is right the moment an
account gains or loses access. The reader can make a dormant follow live, which makes the one
live longest dormant. The catalog still records what a dormant follow's entity does, so nothing
is missing when it is live again.
_Avoid_: paused, muted (the reader did neither), inactive, archived, locked (that is a feature),
suspended.

**Attachment** (of an entity to a film):
A person holding a credit, a studio holding a production-company row, or a film sitting in a
collection. An entity *attaches* when the row appears and *detaches* when it goes; both are
observed by diffing consecutive ingests (the credit history, `film_company_change`, the
`collection_id` field change) and both card after **quarantine**. A film's *admission* counts
as an attachment for every entity somebody follows at that moment (EF-4); for everyone else
the first observation is the baseline. Not to be confused with **Attach** above, which is a
story joining an existing event.

**A trade story can report an attachment before the catalog observes it**, for all three kinds
(EF-13). The card publishes immediately and is a **rumor** until the catalog agrees: the change
row TMDB later writes is stamped `carded_by_event_id` with the card that broke the beat, so it
never cards twice, and once that row clears quarantine the card is upgraded in place to
`confirmed` (EF-10; since ADR-0021 nothing waits on that flip to deliver — the digest carried
the rumor already). A story-formed *detachment* that confirms
supersedes the attachment card it contradicts, exactly as a catalog detachment would (D-2); as
a rumor it supersedes nothing.
_Avoid_: link (that is story→film), credit (only one of the three kinds), join (the SQL word).

**Studio**:
What the product calls a TMDB production company (`entity_type = company`). Following one
delivers the studio's attachments: the films it joins or leaves, by the rebuilt
`film_production_company` rows (EF-5). On screen always "studio"; in code always `company`.
_Avoid_: distributor (TMDB does not distinguish), label, producer (that is a person's job).

**Company swap**:
A film gaining one or more production companies and losing one or more in the same TMDB edit. It is
one event, "B replaces A as a production company", and reaches the followers of every studio it
names. Between companies of one **company group** it is no event at all. Two changes seen on
different days are not a swap, however close (NEU-3076).
_Avoid_: rename, relabel (those are the swaps inside a group, which publish nothing), move (a
franchise change), merger.

**Company group**:
Production companies treated as one when deciding whether a **company swap** happened: the same name
apart from words like "Pictures" or "Entertainment", or both in a short list we keep, such as Sony
Pictures and Columbia Pictures. It does nothing else. A **follow** is still of one studio, and its
page lists only that studio's films.
_Avoid_: parent company (TMDB's field, almost always empty), conglomerate, studio family.

**Franchise**:
A TMDB collection, and nothing more for now (`entity_type = franchise`). Following one
delivers the collection's attachments: a film filed under it, or moved out of it, by the
`collection_id` field change (EF-5). A sequel TMDB has not yet filed under its collection is
missed until it is.
_Avoid_: series, universe, saga, collection (on screen; fine in code).

**Timeline**:
The signed-in home surface: the publication log filtered to the user's follows. Same axis as
the feed (**publication**), same day grouping, same "what's new since I last looked" reading.
The where-clause is `(film IN (titles you follow) AND NOT follower-only) OR event IN
(attachments of entities you follow)` (EF-3, NEU-3066); it is the same clause the digest and the notify pass
read. Unlike the feed, a timeline row remembers its **reach**: a day is laid out in **follow blocks**, and a card
that reached the reader two ways appears in each of them. A story mention reaches an entity
follower only as the entity's first association with, or first detachment from, the film
(EF-13, `first_association_clause`); every other mention is nothing to them. Anonymous readers
see the global feed in its place.
_Avoid_: personalized feed, my feed, stream, dashboard, watchlist (retired: the set of films
you follow is just the Films filter of the follows page), "the feed with a where-clause" (true
of what it selects, no longer of what a row is).

**Reach** (of a timeline row):
The follow that delivered the row: a title follow, or one person, studio or franchise follow.
A row has exactly one reach; a card reached by a director follow and a studio follow is two
rows, and a card on a film the reader also follows by title is a third, in the Films block.
The feed has no reach — nothing filtered it. `via` in the API and the code.
_Avoid_: attribution (the digest's old word for the same fact, retired with its "Following:"
line), source (that is an outlet), origin, provenance (that is where an event was born).

**Follow block**:
One of the four groups a timeline day is laid out in, by the kind of follow that reached its
rows: **Films** (title follows, the film's whole day as the feed shows it), **People**,
**Studios** and **Franchises** (one **entity row** per followed entity). Always in that order;
a block with nothing in it is silence. Each block splits into **update groups** exactly as a feed
day does. The same four blocks shape the digest. On the page the Films
heading renders even on a day it is the only block, and a card that reached the reader two ways
is in both blocks: a cancellation of a film whose director you follow and which you follow by
title is under Films and under People.
_Avoid_: section, group (an **update group** is one level finer), tab, filter
(nothing is hidden; every block renders), entity section.

**Entity row** (on the timeline) / **entity entry** (in a digest):
One followed person, studio or franchise's row under its follow block for one day (or, in the
weekly digest, for the week): the entity's name linked to its page as the headline, then one
line per card the follow delivered — the film's title and parenthetical, linked, followed by
the summary in the event-line style. The film is named on the line because the entity, not the film, is the row. On
the page, source chips sit beneath each line, rows sort by name and a row's lines by film title,
then publication order. An entity the catalog can no longer name renders a type fallback ("a
person you follow") with no link, as the follows page lists it with nulls rather than dropping
it.
_Avoid_: entity card (that is the entity page's own card list), via line (retired, ADR-0019),
film row (that is a Films-block row, headed by the film).

**Last activity** (of a follow):
The publication time of the newest card that would reach this user through this follow — any
beat on a followed film that is not **follower-only**, an attachment or detachment or
cancellation for a followed entity — and the third sort on the follows page (EF-15). NULL when nothing has reached them yet.
_Avoid_: updated_at (that is the row), recent, latest event.

**Alert window**:
How long a film stays *interesting* after release: from announcement until
`PROVIDER_POLL_MAX_AGE_DAYS` after its primary release date, in any TMDB status but
`Canceled` (D-46; `catalog.queries.ALERT_WINDOW_DEAD_STATUSES`). It no longer governs what an
entity follow covers — nothing does, an entity follow covers events, not films (EF-3). It
still bounds the provider poll, which films an entity page lists (its **Upcoming, Recently
released, No release date yet** lists file them, NEU-3070) and which films an
**import** may propose (EF-21; a film outside it is declined before it is fetched, NEU-1505). A **title** follow ignores it entirely — the user asked for
that film, in any state, at any age. The name outlived the alerts it once bounded (ADR-0021):
it is kept because the poll, the entity page and the import all key on it.
_Avoid_: in play (the working set's term, ending on release day), coverage window (retired
with coverage), active, upcoming.

**Import**:
A user's one-off request to bring a watchlist in — a Letterboxd export or a TMDB account's
watchlist — tracked as a job. Started from the import page (`/me/import`, "Import a
watchlist", linked from Settings) or from the first step of **onboarding** (IO-1, IO-3). It reads the watchlist only, proposes the films inside the
**alert window** as a review list, and writes one **title** follow per film the user confirms
(EF-20 to EF-22). It follows no people. A film outside the window never enters the catalog
through an import and never appears on the list: one whose list or search date already says so
is not even fetched, and one only its fetched details give away is dropped before anything is
written (NEU-1505, NEU-1510). The list holds followable films only and states how many titles it
left out. The out-of-window films that imports admitted
before that gate were purged once, follows and all (NEU-1508): a film first observed outside
the window was never announced, so "films are never deleted" did not protect it. An import
that is not confirmed follows nothing, and the user's next import discards it.
_Avoid_: sync, link (nothing stays connected; the TMDB session is dropped when the job ends),
migration, library (it reads a watchlist, not what the user owns or has watched; no
user-facing text says "library", IO-13). "Watchlist" here is always the list held at
Letterboxd or TMDB — "a watchlist", never a bare "your watchlist", which would name something
of ours that was retired.

**Open import**:
The user's import that is still going — queued, running, or waiting on the user to confirm its
review list. A user has at most one; starting another discards it. A list waiting to be
confirmed is still an open import: the work is done, but the user's part is not.
_Avoid_: active (the code's name for the status set, not the reader's), pending, unfinished,
in progress (that is one of its states, not the whole).

**Onboarding**:
The three steps at `/welcome` that a new account is sent to once: import a watchlist, follow a
few people, done. Each step can be skipped. An account is **onboarded** once it reaches the
last step while entitled, recorded as `app.user.onboarded_at` and carried on `/me` as
`onboarded` (IO-6, IO-7). Only two navigations lead there: sign-up, and a sign-in by an
entitled account that is not yet onboarded — so an account granted access after sign-up meets
it at its first sign-in after the grant (IO-10). Nothing links to it, and nothing closes it:
the address still works for an onboarded account (IO-11). Importing later is the import
page's job, not this flow's. It is our word only: no user-facing text says "onboarding"
(IO-13).
_Avoid_: setup wizard, welcome flow, redo onboarding (retired: the flow is not something to
repeat), first-run.

**My films calendar**:
The release calendar narrowed to the films the reader follows — what a subscriber sees when
they ask "what of mine is coming out?". It is the calendar with a where-clause, not a
different kind of surface: same governing-date rule, same buckets, same upcoming-only window,
same date-paged shape as the all-releases calendar, and none of the popularity/runtime cuts
that keep noise off the public listing. Following a director, a studio or a franchise puts
nothing on it (EF-14): only title follows do. On the web it is the first **calendar tab** an
entitled reader lands on, and it never exists for anyone else. The **iCal feed** is its
subscribed form and holds the same films and dates; the only thing the feed adds is a bounded reach into the past, because a subscribed client
drops whatever a feed stops publishing. It has both **calendar kinds**, and the iCal feed is
their union: one subscription carries the theatrical arc and the digital date (D-1542.4).
_Avoid_: watchlist calendar (the old name, retired with the watchlist), my calendar (the nav
item is "Calendar"; the tab is "My films"), follow calendar, personal calendar, personal feed
(that is the timeline), subscription calendar (that is the iCal feed).

**Calendar kind**:
Which of the two calendars a reader is looking at: **In theaters** (the US theatrical arc, wide
and limited) or **At home** (the US digital date). One segmented control under the heading, for
every reader — anonymous ones included — and below the tab strip for an entitled one. The kind
cuts across the **calendar tab** — My films and All releases each have both kinds, and switching
tab keeps the kind — and `GET /calendar` / `GET /me/calendar` take it as `kind=theatrical|home`
(omitted = both, for older clients). Each kind has an address — In theaters carries no segment,
At home is `/at-home` under the tab's path (`/calendar/at-home`, `/calendar/my-films/at-home`;
NEU-1544, ADR-0027) — but it is never a preference (never remembered): without a segment the
page opens on In theaters, and the server renders whichever kind the address names. The home
kind holds the announced digital date and nothing observed: a `now_available` observation never
appears on any calendar (D-1542.1). It renders without the bucket heading, since it has one
bucket (NEU-1542).
_Avoid_: filter, mode, category, "rent/buy/stream view" (the view holds one announced date, not
three observations), "digital tab" (it is not a tab).

**Digest**:
The one delivery of a user's timeline by mail — daily or weekly, their choice, never both, and
nothing arrives outside it (ADR-0021). It carries every card the timeline carries, `rumored`
ones included (EF-7; NEU-1437), and nothing is cut: there is no cap and no lead card. The
**daily is the timeline day, reproduced in mail** — the day heading, its poster strip, its
**follow blocks**, their **update groups**, its film and entity rows — one feed day
per publication day the batch spans. The **weekly reads by entry, not by day**: the same
blocks and groups, but one **film entry** or **entity entry** per film or entity across
the week, its lines in publication order. On the **slate day** either cadence carries the
**slate** after the timeline. How soon a reader hears about a beat is the cadence they chose; there is
no faster channel. A **free account** gets the weekly or none: the daily is **locked** to it, and
a daily choice it made while **entitled** is kept and read as weekly until it is entitled again.
_Avoid_: newsletter, summary email, notification, "the weekly slate mail" (the slate is a
section, not a cadence), alert (retired: the per-beat interrupt mail D-32 whitelisted, removed
by ADR-0021), push / push whitelist (retired with it: no beat interrupts anybody), highlights
(nothing is selected out).

**Slate**:
The upcoming US dates — theatrical and digital — for the films a user follows by
title, over the next 7 days, soonest first. The same set the my-films calendar and the `.ics`
feed list (EF-14): a slate cannot name a date the calendar would not, and in the mail it is
split by **calendar kind** — In theaters, then At home — each kind **the my-films calendar
reproduced** for that kind: date heading, the theatrical kind's release-type bucket, the
calendar's film row. It **follows** the timeline in the mail. A date set or moved since the
previous slate day is marked as such; the marker is the one thing the slate shows that the
calendar page does not.
_Avoid_: calendar (that is the surface), upcoming releases (that is the public page), watchlist,
"the slate mail" (the slate is a section after the news, not the mail's reason), "this week's
releases" (it is the user's followed films only).

**Slate day**:
The one weekday, product-wide, on which a digest carries the slate: the weekly cadence's
send day, and the daily cadence's one slate-bearing morning. Thursday.
_Avoid_: digest day, send day.

**Lead film** (of a digest):
The film carrying the most significant beat in the mail, by beat significance, **film order**
breaking ties. It names the subject line and the preheader, and nothing else: it is
not rendered differently from any other film, and the mail has no lead card. It need not be the
mail's first row, which film order alone decides.
_Avoid_: hero, headline (that is a release date), top story, lead card (retired).

**Film entry** (in a digest):
One film's block under the Films follow block of a digest: the film's header (title,
parenthetical, headline release) and its beat lines. Title follows only, so it never says
which follow put it there. In the daily it is one film-day, as on the timeline; in the weekly
it is the film's whole week. Every entry renders; nothing is cut.
_Avoid_: card (that is one beat on screen), item, row, "Following:" line (retired: a film
entry is always a title follow, and an entity's cards are the entity entry's).

**Home-release date**:
The US digital (TMDB type 4) release date, singular. Part of the displayable set beside the
theatrical arc: listed on the film page and the At home calendar, and carded as a
`release_date` event when set or moved. It is the forward-looking half of home-release
tracking — the only source that says "arrives October 14" *before* it happens. The physical
date (type 5) is stored and never displayed, carded or listed (NEU-1542, ADR-0023): the site
follows a film to the first day you can watch it at home, and the disc lands after that.
_Avoid_: streaming date (streaming is observed, not announced), VOD date, physical release, disc
date, Blu-ray date.

**Now-available event**:
The catalog-sourced event raised the first time a title is observed on any provider for a
monetization type (`flatrate` / `rent` / `buy`), from the watch-providers poll, **on or after
its US digital date**. An observation before that date — or on a film with no US digital date
at all — is a **hold**: TMDB lists pre-orders as plain `buy` offers with no flag, so the poll
believes an offer only once the announced home-release date has landed, and writes nothing
until then (NEU-1538, D-1538.1–2). Insert-only: the first believed observation cards it; the
title then goes quiet for that type forever, so a move between services produces nothing.
That silence is deliberate — service-to-service churn is a non-goal, and the upstream data
cannot give advance warning of a title *leaving*.
_Avoid_: availability change, provider change, streaming update, pre-order (a held offer is
not an event of any kind).

**Where to watch** (retired):
D-29's film-page box of a film's *current* US carriers, from a snapshot the provider poll rebuilt
daily. Removed with its table by ADR-0023 (NEU-1542): it promised an accuracy across time the site
does not provide. The phrase survives only as the label of the film page's **Where to watch (TMDB)**
button, beside Follow and Trailer under the title (NEU-3071), which links out to TMDB's own watch
page once the film has a US date behind it. `now_available` cards keep their JustWatch credit.
_Avoid_: describing anything on the site as "where to watch" data; providers box; availability
box.

### Web: the calendar

**All-releases calendar**:
The public release calendar: every tracked film reaching a US release date, upcoming-only,
paged by date. It is the calendar an anonymous visitor sees, the one the server renders, and
the one a signed-in reader reaches from the second tab.
_Avoid_: public calendar (true, but it is also what a signed-in reader sees on that tab),
global calendar, full calendar, release calendar (the old page heading).

**Calendar tab**:
One of the two views a signed-in reader with a verified address can switch between under the
Calendar heading: "My films" and "All releases". Anyone else has no tabs at all: not a locked
tab, not a disabled one, just the all-releases calendar. Each tab has an address: the
all-releases tab is `/calendar` (for everyone), the My films tab is `/calendar/my-films`, and
the nav sends a reader who has the tabs to the latter (NEU-1544, ADR-0027). Anyone else who
lands on a My films address is moved to its public twin. My films lists the films of the
reader's **live** title follows. The
**calendar kind** cuts across it: switching tab keeps the kind.
_Avoid_: mode, filter (the my-films calendar is a different set, not the same set filtered
on the client), locked tab.

### Web: the feed and the film page

**Update group**:
The heading a beat sits under, which says what kind of update it is. There are five, always in
this order: **In the news** (a trade outlet has covered it, whatever it is), **Film updates** (the
film itself: release dates, production status, cancellation, trailers, where to watch), **Cast and
crew changes** (people joining or leaving), **Studio and franchise changes** (companies and
collections joining or leaving, which only their followers see) and **Other updates** (a type the
reader's surface does not know). A beat is in exactly one: In the news if it has a linked story,
otherwise the one its type picks, and never the one its confidence would suggest. It moves to In
the news the day a story joins it, without changing day. The groups are the same on the feed, the
timeline and the digest. Film, person, studio and franchise pages have no group headings: they list
**update rows**, and the group only picks a row's **trust note** (NEU-3085). On the timeline and in
the digest the groups repeat under every **follow block**. A film (or entity) has one row per group
per day, holding everything of that kind that happened to it. An empty group is silence, never a
placeholder line. In the news leads, and that is the only way the other groups read as lighter:
the text has the same size, weight and colour in all of them. In the news lines name their beat
with a badge. The other groups' lines do not, except under Other updates, whose heading names
nothing.
_Avoid_: Not yet reported (the old heading, retired by NEU-3082 because it promised a story that
almost never came), unconfirmed updates, via TMDB (older headings still), update type (the finer
headings inside Not yet reported, such as Cast, Release date and Attached, retired with it),
demotion (the old name for how that section read as lighter), section, category, event type (that
is the beat's own classification, one level finer).

**Update row**:
One beat in the flat list on a film, person, studio or franchise page: the film's title (not on the
film's own page), the sentence, then one line with the day it happened and its source. The source is
the outlets that covered it or, if none has, the **trust note** of the **update group** its type is
in. The date is when the beat happened and never when we published it, so a row and My feed can date
the same beat days apart (ADR-0016). Rows run newest first, with no day or group headings, and the
list has a **fold** (NEU-3085).
_Avoid_: card (the feed's and the API's word for a published event), line (one sentence of a feed
row), feed row (one film's day in one group), first seen (the old second date).

**Trust note**:
The words under an update group's heading, or on an **update row** that names no outlet, that say
where the update comes from and how far to rely on it: "From TMDB" under Film updates, and "Listed
on TMDB, not verified" under Cast and crew changes, Studio and franchise changes and Other updates.
In the news has none, because each line names its outlet. It speaks for the whole group, where the **confidence badge** speaks for one In
the news card. "Not verified" means anyone can edit that part of TMDB and nobody has checked it.
"From TMDB" says where a fact came from, not that it is right.
The **info panel** explains it at more length.
_Avoid_: unconfirmed (the badge's word), rumored, disclaimer, source (that is an outlet), help text
(that is the info panel; this is part of the heading).

**Info panel**:
A short explanation a reader opens from a small "i" beside a title, and which stays closed until they
do. There are two. "Where updates come from" says how far to trust each kind of update, once per page
that lists updates. "Which dates we show" says which countries' dates a film page lists. It explains
what is on the page and never holds the only warning: the **trust note** is always printed.
_Avoid_: tooltip (that opens by hover, which a phone does not have), help text, legend, popover.

**Follow cue**:
The sentence under a film's Follow button that says what following gets you. It is for people who
follow nothing: signed-out visitors, unverified accounts, and signed-in readers whose follow
list is empty. It goes by what someone follows now, not by what they ever followed.
_Avoid_: tooltip, locked copy (that says why the button is disabled), call to action.

**Film order**:
The one order a day's films come in: most popular first, by TMDB's popularity today, the title
breaking ties. It holds under every heading of All updates, in the timeline's Films block and
among the digest's film entries, so a film has one place in a day wherever the day is read. What
happened to a film, and how many outlets covered it, play no part. Popularity moves daily, so a
past day may reorder. Entity rows are outside it: they run by the followed entity's name.
_Avoid_: significance (that ranks a film's beats, not films), importance, ranking, trending, sort
order.

**Poster strip**:
The row of posters under a day heading on the grouped feed and the timeline, and over a day
(or the week) of the digest: one poster per film that has one, at most eight, each linking to
its film. Its order is the day's **reading order**: a film's poster sits where the film first
appears when the day is read top to bottom, follow block by follow block, **update group** by
update group, row by row, and line by line within an entity row. A film that appears twice has one
poster, at its first appearance. On All updates it passes over films behind a **fold**, and opening
one does not change it. The strip has no order of its own: whatever rearranges the rows rearranges
the strip.
_Avoid_: lead posters, day leads (the code's old name for a rule the strip no longer has),
news-first (true on the grouped feed only as a consequence of group order, and not on the
timeline), thumbnail row, carousel (it clips; it does not scroll).

**Fold** (of a list):
A long list cut to its first few rows, with a **Show all** button under them that opens the rest in
place and then reads "Show fewer". A list folds to five rows unless its page says otherwise, and
only when that hides at least three: a button that reveals one name is not worth its height. The
folded rows are still on the page, only hidden, so search engines see them and a link to one opens
the fold and lands on it. One rule for film, person, studio and franchise pages (NEU-3071) and for
All updates, where each **update group** of a day is a list of its own (NEU-3084). **In the news**
never folds on All updates, and nothing folds on the timeline or in the digest, which hold only what
the reader follows. It shortens by position alone and says nothing about a row's worth.
_Avoid_: collapse (a closed section, such as Crew, hides everything under its heading), truncate
(the plot's "More" cuts text, not rows), load more (that fetches rows the page does not have yet),
pagination.

**Upcoming, Recently released, No release date yet**:
The three lists of films on a person, studio or franchise page. A film is in exactly one, by the
single date its row shows, its **headline release**: today or later is Upcoming, earlier is Recently
released, none is No release date yet. The exception is a film with no date whose **film stage** is
Released, which is Recently released. The lists sort the films a page reaches and don't decide which
those are; the **alert window** and **in play** do that. So a film already open abroad, with its US
date still ahead, is Upcoming here though it is no longer in play (NEU-3070).
_Avoid_: coming soon (the list runs years ahead), in development (a film stage, and a film with no
date may be shooting or wrapped), undated as an on-screen word.

### Web: the timeline

**Confidence badge**:
The `unconfirmed` marker on an In the news event card, shown only when the event is not
`confirmed`; a confirmed card carries none (NEU-3074, which retired the `confirmed` pill on every
card because nearly every news item is confirmed). The backend says `rumored`; the badge says
`unconfirmed`, and anything the frontend does not recognise also reads `unconfirmed`. Cards in the
other **update groups** carry no badge: their **trust note** speaks for them. On an **update row**
the rule is the same, though no heading says In the news: only a beat with a linked story has one.
"Unconfirmed" means a trade reported it and we are not sure it is true. It appears only here and in the
"(unconfirmed)" release-date parenthetical.
_Avoid_: veracity heading, section badge, rumored (on screen), confirmed badge (there is none).

### Web: the home page and access

**Bottom bar**:
The row fixed to the bottom of the screen on a phone: the main pages the reader has, then Search. A
signed-in reader with a verified address has My feed, All updates and Calendar; anyone else has
Updates and Calendar, because for them the two feeds are one page. It is on every public page and on the reader's own
Follows, Import and Settings, and never on admin pages or on sign-in, signup and other account forms.
Where it shows, the menu in the header holds only the account links. A wide screen has no bar: the
same pages are in the header.
_Avoid_: tab bar, tabs (the **calendar tabs** are tabs), footer (that is the text at the end of the
page), mobile menu (that is the one in the header).

**Timeline hint**:
A first-party cookie (`timeline_hint=1`) on the site origin that the browser writes for itself
when the account last resolved with a verified address, free or entitled, and clears when it
resolves anonymous or unverified, or on logout (NEU-1468, ADR-0026, ADR-0039). It predicts that
`/` will be the reader's timeline so the server can render the timeline skeleton, and the nav
its two-item form, before `/me` has answered. A film page leaves out the **follow cue** for it. It proves nothing and grants nothing:
the API never sees it, and a stale one only costs a skeleton-to-feed swap or a late cue. The
session cookie is a different thing on a different origin.
_Avoid_: session hint, auth cookie, logged-in flag (an unverified account is signed in without
it, and it is not evidence of anything), login cookie.

**Access state**:
What `useFollowAccess()` answers about the viewer: **anonymous** (no account, which is also what
the server render sees), **unverified** (signed in, address not yet verified, so it cannot
follow), **free** (a verified **free account**), **ready** (signed in, verified and entitled),
and **hinted** (no account yet, the timeline hint is present, and an account read is in
flight). Hinted is a waiting state, never a resolved one: only the home page, the nav and the
**follow cue** act on it; every other surface treats it as anonymous until `/me` answers.
_Avoid_: auth state (that is signed in or not; access is the four-way split plus the wait),
pending/loading (hinted is not "still loading" in general, it is loading _with_ a prediction),
entitlement (one of its inputs, not the state), locked (no account is locked since ADR-0039; a
feature is).

### Signup and the waitlist

**Invite-only**:
The state of signup while opening an account takes an invite code. Signup is not closed in this
state: an invite still opens it, and a visitor without one is offered the **waitlist** while it
is open. It is the state signup was in before anyone could open a **free account** (ADR-0039),
and the one it returns to if open signup has to be rolled back.
_Avoid_: closed (nothing an admin can still let people through is closed), private beta, gated.

**Waitlist**:
The email addresses whose holders asked to be told when subscriptions open. Being on it
promises one **launch notice** and nothing else: not an invite, not an account, not a place in
a queue. An anonymous visitor joins with an address and nothing more; a **free account**
joins as itself, and a visitor's place becomes their account's if they later sign up with the
same address. It opens and closes on its own, whatever signup is doing.
_Avoid_: queue, early-access list, beta list (all promise getting in), mailing list, newsletter
(both promise more than one mail), subscribers (those pay).

**Bare entry** / **held entry**:
The two kinds of **waitlist** entry. A bare entry is a visitor's address and nothing else; a held
entry belongs to an account and stores no address, reading the account's current one instead. An
address an account holds never has a bare entry, so each person is on the list once: a visitor
who joins with an account's address joins as that account, and signing up turns the bare entry
for the new address into the account's held one.
_Avoid_: anonymous entry, linked entry, claimed entry.

**Launch notice**:
The one mail the **waitlist** is owed: subscriptions are open, and here is where. It is the
first mail a visitor on the waitlist ever receives, since joining sends none, and it carries the
link that takes them off. An **entitled** account's entry is marked as done without one, having
nothing to buy. Within 30 days of the first one sent, the daily **purge** job empties the whole
waitlist.
_Avoid_: announcement, launch email, newsletter, invite (an invite is a code that opens signup,
and the waitlist does not promise one).

### Subscription and billing

**Entitled**:
What an account is while it has what only a **subscription** or a **comp** gives: follows without
the **follow limit**, the daily digest, imports and the iCal feed. An account is entitled by a
subscription, by a comp, or by both, and for as long as the later of the two runs. Losing it
makes the account a **free account** again and removes nothing the account owns: follows beyond
the limit become **dormant**.
_Avoid_: premium, pro, upgraded (there is one paid tier), active (an account is active whether or
not it is entitled), unlocked.

**Free account**:
An account that is not **entitled**. It costs nothing and anyone may open one. Once its address
is verified it can hold follows up to the **follow limit**, read My feed and its own calendar,
and get the weekly digest. A **subscription** is always bought by an account that already exists
(ADR-0039).
_Avoid_: free tier, free plan (a plan is monthly or annual), trial (that is the first 14 days of a
**subscription**), locked account (**locked** describes a feature, not an account), basic, guest.

**Locked** (of a feature):
What a feature is to a **free account** that cannot use it: imports, the iCal feed and the daily
digest. The feature is shown with what it does and an offer of the **subscription**. It is never
said of an account, and never of a follow (that is **dormant**).
_Avoid_: disabled, hidden, paywalled, gated.

**Subscription**:
The paid arrangement that makes an account **entitled**: one of two plans, monthly or annual,
renewing until it is cancelled. An account has at most one. It is sold in the US only (ADR-0038).
_Avoid_: membership, plan (a plan is which of the two the subscription is on), follow (that is
interest in an entity), the iCal feed's "subscribed" calendar.

**Subscriber**:
An account with a **subscription** that has not ended, its **trial** and **grace period**
included. An account entitled only by a **comp** is not a subscriber.
_Avoid_: member, customer (that is Stripe's record of the payer), paid user, waitlist entrant.

**Comp**:
Access an admin gives an account by hand, until a date, with no payment. It stands beside a
**subscription** and neither shortens the other: an account with both stays **entitled** until
the later one ends.
_Avoid_: grant (the word the code used before there was anything else; a comp is the admin's
kind), free tier, gift, invite (an invite opens signup and gives no access).

**Trial**:
The first 14 days of an account's first **subscription**, which are free. The card is taken at
the start and charged when the trial ends unless the subscription was cancelled first. An account
gets one: a purchase that would start a second is cancelled, with nothing charged (NEU-3442).
_Avoid_: free tier, demo, preview, free month.

**Paid period**:
The stretch of time a **subscription**'s latest charge covers: a month or a year. A cancelled
subscription stays **entitled** to the end of it, except one cancelled by asking for the account
to be deleted: that ends it at once, and the unused part is refunded.
_Avoid_: billing cycle, term, renewal (that is the charge that starts the next one).

**Grace period**:
The 7 days after a renewal charge fails, during which the **subscriber** stays **entitled** while
the card is retried. If no retry succeeds the **subscription** ends.
_Avoid_: dunning (the provider's word), past due, the 14 days an account spends **pending
deletion** (that is not a grace period).

**Reconcile**:
The daily check of every **subscription** that has not ended against what Stripe says of it. A
difference is corrected on the spot, and one that changed whether or until when an account is
**entitled** is a *repair*, which fails the **run** so that somebody looks for the cause.
_Avoid_: sync (that is what each Stripe event does), backfill, audit.

**Renewal notice**:
The mail that tells a **subscriber** their **subscription** is about to renew: 30 days before for the
annual plan and 7 for the monthly, except that once a year a monthly subscriber's goes at 30 too.
One per renewal. It is *late* when it goes after its day, which only an annual one can.
_Avoid_: reminder (Stripe's mail before a **trial** ends), receipt, invoice, upcoming (Stripe's
event).

**Purchase confirmation**:
The part of the mail sent after a purchase that a **subscriber** keeps: the plan and its price,
when the card is first charged, that the **subscription** renews until cancelled, how to cancel,
and a link to the terms. It reads the same whichever mail carries it.
_Avoid_: receipt (Stripe's mail for a payment), welcome mail (the whole mail to a new account, of
which this is one part), **renewal notice** (that comes before a later charge).

**Support address**:
The one email address a customer writes to for help. The support page and the terms give it, the
**renewal notice** names it, and a reply to any billing mail goes to it. A person reads it.
_Avoid_: contact address, help desk, reply-to (that is one of its uses), privacy address (the
separate address for requests about personal data).

### Accounts

**Pending deletion**:
The state of an account from the moment its owner asks for it to be deleted until it is
**restored** or **purged**, 14 days later. The account is signed out everywhere and nothing is
delivered to it (no digest, no iCal feed), but nothing it owns is removed: its follows,
settings and history are all still there, so a restore loses nothing. The address stays taken.
_Avoid_: deactivated, suspended, disabled (all imply a state an account can sit in; this one
always ends), soft-deleted (a storage word), cancelled (a subscription is cancelled, an account
is not).

**Restore**:
What the owner of an account **pending deletion** does to keep it: they sign in with the right
password and then say yes when asked. Signing in alone restores nothing. After a restore the
account is exactly as it was, minus its sessions and its **subscription**, which the deletion
request cancelled and refunded and a restore does not bring back.
_Avoid_: reactivate, undelete, cancel deletion, recover (that is what a password reset does).

**Purge**:
The final, irreversible removal of an account that stayed **pending deletion** for its full 14
days, done by a scheduled task and never by a request. It removes the account and everything
that belongs to it, including the sign-in attempts recorded against its address and its customer
records in Stripe.
_Avoid_: delete (the owner's request is a deletion; the purge is what carries it out), expire,
clean up.

**Data export**:
The single file an account's owner downloads from the settings page holding everything the
service records about them: the account itself, its digest cadence, its follows by name, its
import history, its delivery history, its live sessions, the failed sign-in attempts against
its address, when it joined the waitlist and its subscription. It never contains a credential: no
password hash, no session identifier, no token. It is a copy, not a backup: nothing can be
imported from it.
_Avoid_: backup, archive, download (too vague), takeout, GDPR export (the product is US-market,
ADR-0024).

**Session**:
One browser signed in to an account, from its sign-in until it signs out, is signed out from
another session, or lapses after 30 days. The owner sees their live sessions on the settings
page and can end any of them except by ending the one they are using, which is signing out.
_Avoid_: device (one device can hold several sessions), login (the act, not the thing it
opens), token.

### Images

**Image host**:
Where every poster, person photo and studio logo on the site and in the digest is served from:
ours, not TMDB's. A reader's browser asks it and nobody else. It answers from its **stored
images**, and gets one it lacks from TMDB on the spot.
_Avoid_: CDN, image proxy (it keeps what it fetches), image server, mirror (a mirror is meant to
last, and TMDB's terms do not allow that).

**Stored image**:
Our own copy of one TMDB image at one of the sizes the site shows, exactly as TMDB made it. It is
temporary: it is **renewed** from TMDB while the catalog still names it, and otherwise expires
inside the six months TMDB's terms allow.
_Avoid_: cached image (a browser's copy is that), asset, thumbnail, mirrored image.

**Image coverage**:
The share of the images the catalog names, counted once per size, that are **stored images** right
now. It is what says whether the site would keep its pictures through a TMDB outage.
_Avoid_: hit rate (that measures requests, not images), completeness.
