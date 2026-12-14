# NEU-3031 — Spike: test the link/news/cluster split against the end result, with pre-model ML arms

**Ticket:** NEU-3031 (parent) · **Children:** NEU-3036 (scorer and replay), NEU-3037
(training labels, pre-model steps, shortlist), NEU-3038 (hold-out and result), each blocked by
the one before ·
**Related:** NEU-3012 (the benchmark that raised the question), NEU-3013 (routing, done),
NEU-2958 (reject-side cutover) ·
**ADRs:** `../adr/0004-clustering-stays-with-the-llm.md`,
`../adr/0008-lexical-only-candidate-retrieval.md`,
`../adr/0009-zero-candidate-stories-reject-without-a-model-call.md`,
`../adr/0033-a-rule-may-reject-a-story-only-the-model-links-one.md`

Written by `/personal:planit NEU-3031` on 2026-12-13, from an interview with Tom. This file is
written before any arm runs. Where it and a ticket's description differ, this file governs.

> **2026-12-13, NEU-3039.** A fourth child, NEU-3039, sits between NEU-3037 and NEU-3038. Its
> spec, `NEU-3039-more-taggers-and-tmdb-people-signals.md`, amends D-3031.8 (the taggers
> compared), D-3031.9 (the ranker's inputs), D-3031.17 (the children) and *Out of scope* (a
> candidate source keyed on people is in scope). It also rewinds TMDB credits to each story's
> day in the replay, which NEU-3038 reads the hold-out with. Everything else here stands.

> **2026-12-14, NEU-3038.** Its spec, `NEU-3038-hold-out-reading.md`, amends D-3031.15
> (`ml/` stays, and its removal moves to a cleanup ticket after NEU-3045 and NEU-3046),
> § *The hold-out* step 2 (three runs of every arrangement), § *Labels* (two review passes,
> film and news and then events) and § *Spend* (Opus's proposals are about $10, not $60). The
> window, the adoption rule and the $120 cap stand.

## Problem

The pipeline does four jobs: name the film a story is about, decide whether the story is
production news, group stories into events, and summarize each event. They run as fixed
stages, each tuned against its own metric. Nobody has tested whether that split, or those
metrics, give the best end result.

NEU-3012 showed the stage metric can point the wrong way. Link F1 failed both Claude models,
yet on what production should publish they scored 0.80 to 0.82 against the production model's
0.70 to 0.71, and about 40% of what the production model links is not production news.

ADR-0033 closed two things: a non-model decider linking a story, and NER. It tested neither a
pre-model step that improves the model's own answer nor a classifier trained on labelled
stories. This spike re-tests both closed sides on the end result.

## Facts checked on 2026-12-13

- **The link fixture does not look like production.** 1,018 of its 1,175 stories are from
  Google News. Production's stories with a candidate set, decided since 2026-11-09 (local
  copy, last ingest run 2026-12-11 01:00 UTC), include none: ScreenRant 4,819, Variety 1,097,
  Deadline 849, The Hollywood Reporter 495, The Wrap 369, Screen Daily 315, IndieWire 127,
  Filmmaker Magazine 15. 46% of fixture stories are `about` a film. Production links about 8%.
- **Production decides about 1,700 stories with a candidate set a week.** Weeks of 2026-11-09
  to 2026-11-30: 1,865, 1,715, 1,646, 1,782. From 2026-12-07 to the last ingest run: 1,078.
- **The fixture's labels are uneven across the four jobs.** 1,175 stories carry a film label,
  930 a news-value label, 42 an `event_group`, and there are 4 summary cases.
- **News value has no field of its own in the link reply.** It is `reason: "not-news"` with a
  category (`src/upmovies/link/linker.py:165-170`), and the parser turns it into a rejection
  that keeps no film. A not-news story's identity is lost at link.
- **Nothing replays the pipeline end to end.** `run_link_ingest`
  (`src/upmovies/link/pipeline.py:496`) reads the wall clock and takes no date.
  `validate_linking.py` keeps no events. `validate_clustering.py` sends no existing events.
- **The pieces a replay needs take a date.** `build_candidate_index(session, as_of=,
  history_at=)`, `select_candidates`, `link_retrieval_story_batch`, and
  `build_cluster_request(session, film_id, attach_limit, run_date, max_tokens)` followed by
  `apply_cluster_decisions`, whose date logic reads `plan.run_date`.
  `scripts/measure_rule_verdicts.py` already builds one index per day this way.
- **What is published is decided after the cluster reply too.** `apply_cluster_decisions`
  (`src/upmovies/link/cluster.py:830`) applies singular-beat dedup, `casting-recorded`
  rejections, stale-stage rejections and the attach-to-create re-route. It needs a database.
- **Prompts and replies are not stored.** `ingest.llm_call` holds tokens, latency and cost
  only, so a past call cannot be read back. It has to be made again.
- **Retrieval offers a mean of 33.93 candidates a story** on the fixture at production's
  values (T = 0.5, K = 47), and 439 of 1,175 stories sit at the cap. Each candidate carries a
  score, which is not sent to the model.
- **Claude rates** (`src/upmovies/llm/pricing.py`), input / output per million tokens: Haiku
  5.5 $0.10 / $0.50, Sonnet 5.5 $2 / $10, Opus 5.5 $4 / $20. NEU-3012's link runs over 1,175
  stories cost $0.64 on Haiku 5.5 and $11.38 on Sonnet 5.5, so about $0.55 and $10 per 1,000
  stories, and about $20 on Opus 5.5 at twice Sonnet's rates.
- **Review tooling exists for rulings.** `scripts/build_rule_verdict_review.py` builds a page
  whose rulings download as JSON, and `rule_scoring.parse_rulings` reads them.

## Vocabulary

Two terms are added to `CONTEXT.md` with this spec:

- **Should publish** (of a story): its correct link verdict is a link. It is about one tracked
  film and it is production news.
- **Arrangement**: one way of dividing the pipeline's jobs among pre-model steps and model
  calls, with the model for each call.

Used in this file only:

- **True event**: a set of should-publish hold-out stories that Tom's rulings place in the
  same event of the same film.
- **Published event**: an event an arrangement's replay created or attached a story to,
  counted by the window's stories in it.
- **Pre-model step**: anything that runs before a model call and changes what the model sees
  or whether it is called: the reject rule, a title tagger, the news-value classifier, the
  candidate ranker.
- **Rejecter**: a pre-model step that rejects a story with no model call.

## Decisions

**D-3031.1 — Everything is open, and only the end result judges it.** An arm may help the
model, reject a story without it, or link a story without it. ADR-0033's per-side bars and its
re-opening conditions do not gate this spike. ADR-0033 stands as the decision in force until
NEU-3038 reads the result.

**D-3031.2 — The judged score is event F1.** See [The event score](#the-event-score). Recall
is counted per event because an event usually has several stories: losing the fifth report of
a casting loses no news. Per-story figures may be printed beside it and judge nothing.
Summaries are not judged and the summarize stage is not replayed.

**D-3031.3 — The hold-out is fresh production stories.** Every story with a candidate set
fetched from 2026-12-07 00:00 UTC up to the last whole UTC day in a `task db:refresh` taken
when NEU-3038 starts. If that is more than 3,000 stories, the window ends at the last whole
day that keeps it at or under 3,000. Nothing waits on the calendar: the days spent on
NEU-3036 and NEU-3037 add stories for free. The fixture is training and tuning data only.

**D-3031.4 — Opus 5.5 proposes hold-out labels and Tom rules on the pool.** See
[Labels](#labels). Rejected: Opus's labels standing after a calibration sample, which is a
Claude judge scoring Claude arms. Rejected: Tom labelling every story, about 1,700 a week and
mostly obvious rejections.

**D-3031.5 — Trained arms learn from the fixture and from model-labelled production weeks.**
See [Training data](#training-data). Rejected: production's stored verdicts, which would teach
a classifier the production model's news-value errors. Rejected: the fixture alone, which is
87% Google News.

**D-3031.6 — Two new splits are explored beside today's.**

- `gate>link`: a news gate says production news or not. Only news goes on to a link call that
  judges identity alone.
- `identity>cluster-news`: the link call only names the film. The cluster call, which already
  sees the film's existing events, also decides whether each story is news. A re-report of a
  known beat is not news, and only the cluster call can see that the beat is known.

Rejected: one call per film and day deciding identity, news and event together. A story with
several candidate films would appear in several calls and need a tie-break rule, and it is
the costliest to build. Rejected: keeping today's split and varying only the model, which
leaves the ticket's question unanswered.

**D-3031.7 — A film-title tagger is tried four ways.**

1. **Prune candidates.** The model is offered only films matching a tagged span.
2. **Reject with no title span.** A story with no tagged film title is rejected with no model
   call. This is a rejecter.
3. **Flag untracked films.** A tagged title that matches no catalog film is passed to the
   model as a hint that the story is about a film backlotter does not track.
4. **Features.** Tagged spans are inputs to the news-value classifier and the candidate
   ranker.

**D-3031.8 — Taggers: off the shelf first, fine-tune only if short.** GLiNER, asked zero-shot
for film titles, and spaCy `en_core_web_trf` run as they ship. Haiku 5.5 title extraction is
the ceiling. They are compared on **title recall**: of stories about a tracked film, the share
where a tagged span matches that film's title or an alternative title, measured on the
fixture's `about` rows and on the training weeks' should-publish stories. If the best
off-the-shelf tagger's title recall is more than 0.05 below the ceiling's, one token
classifier is fine-tuned on spans derived from the training weeks and measured once. Spans
per story is reported beside recall, since a tagger that tags everything has perfect recall.

**D-3031.9 — Two more trained pre-model steps.**

- A **news-value classifier**: headline and dek in, a score out. As the news gate it is a
  rejecter. Start with the simplest model that could work (TF-IDF and logistic regression)
  and add complexity only if it scores better on the training weeks.
- A **candidate ranker**: it re-orders a story's candidate set and keeps the top few. Inputs
  are the retrieval score, title-span matches and catalog fields already in the index.

**D-3031.10 — A rejecter keeps at least 0.99 of should-publish stories.** Each rejecter's
cut-off is the most aggressive one that keeps at least 0.99 of should-publish stories on the
fixture's hand labels and, separately, on the training weeks. It is the survival bar ADR-0033
set for the reject rule. The reject rule itself (`link/rule.py`, frozen) may be part of any
arrangement as it stands.

**D-3031.11 — Explore before 2026-12-07, then read a shortlist once.** Every arm and
combination is explored on the training weeks. Then `today` and at most five named
arrangements run on the hold-out, and that reading is the result. No arrangement is changed
and read again. See [Exploration](#exploration) and [The hold-out](#the-hold-out).

**D-3031.12 — The adoption rule.** See [The adoption rule](#the-adoption-rule).

**D-3031.13 — An arrangement must be affordable to be shortlisted.** Its projected Anthropic
spend a month, for the whole pipeline with cluster and summarize included, is under $139
(NEU-3012's headroom). The projection uses NEU-3012's method (D-3012.9) on the arrangement's
own token counts. Sonnet 5.5 on link fits. Opus 5.5 on link does not.

**D-3031.14 — Model spend is capped at $120 for the whole spike,** all providers together.
See [Spend](#spend).

**D-3031.15 — ML code lives in its own project.** A top-level `ml/` uv project with its own
`pyproject.toml` and `uv.lock`, and a compose service behind a profile so `task up` does not
start it. CPU only. The app image and `/opt/prefect-venv` never gain an ML library
(ADR-0004). `ml/` never imports `upmovies`, and no script under `scripts/` imports an ML
library: they exchange JSONL files. If fine-tuning is triggered, that one step may run on the
host for its GPU, from the same lockfile. Ruff lints `ml/` from the root config. If NEU-3038
adopts no ML step, it removes `ml/` and the service.

> **2026-12-14, NEU-3047.** NEU-3038 adopted ML steps, so `ml/` stays and becomes production
> code: it also serves them as an inference service (`ml_serve`, ADR-0035), and the app and
> `ml/` now exchange JSON over HTTP as well as JSONL files. Everything else here stands: the
> app image and `/opt/prefect-venv` gain no ML library, and neither project imports the other.

**D-3031.16 — The replay uses a scratch database and the real cluster apply.** See [The
replay](#the-replay). Rejected: an in-memory replay, which skips the rules that shape what is
published. Rejected: a date parameter on `run_link_ingest`, which changes production code.

**D-3031.17 — NEU-3031 is a parent with three children,** one PR each, in order: NEU-3036,
NEU-3037, NEU-3038.

**D-3031.18 — ADR-0033 carries a dated note now** saying this spike re-tests both closed
sides on the end result. NEU-3038 adds the outcome.

## The event score

Inputs: an arrangement's published events over a window, and the window's true events.

- A published event is **right** for a true event when more than half of its window stories
  belong to that true event, on the same film, and no other published event holds more of
  that true event's stories. On a tie the earliest-created published event is the right one.
- Every other published event is wrong. That covers an event of stories that should not
  publish, an event on the wrong film, a second event for a true event already matched (a
  duplicate on the timeline), and an event that merges two true events without a majority.
- A true event is **found** when some published event is right for it.

Event precision is right published events over published events. Event recall is found true
events over true events. Event F1 is their harmonic mean. With no published events precision
is 0, and with no true events the score is undefined and the run is not judged.

The scorer is a pure function in `src/upmovies/link/metrics.py`, beside
`compute_cluster_metrics`. It is keyed on story URL, as the cluster metrics are.

On the training weeks the true events are model-labelled (see [Training
data](#training-data)), so an event score there ranks arrangements and proves nothing.

## The replay

`scripts/replay_arrangement.py --arrangement <name> --from <date> --to <date>`:

1. Makes a scratch copy of the local production database. How is the implementer's choice.
   The `upmovies` database is never written.
2. Rewinds the copy to the window's start: events created on or after it are deleted with
   their story rows, and the window's stories are reset to `pending` with no film.
3. Walks the window one UTC day at a time, by `fetched_at`. For each day it builds the
   candidate index with `history_at` on that day, as `measure_rule_verdicts.py` does, runs
   the arrangement's pre-model steps and link call over that day's stories, then runs the
   cluster call per film with `run_date` set to that day and applies it with
   `apply_cluster_decisions`.
4. Writes one JSONL row per published event (film, event id, type, story URLs) and the raw
   replies of every call, with tokens and cost.

- **An arrangement is a named configuration** of the harness: which pre-model steps run,
  which calls are made with which prompt and model, and every threshold. `today` is
  production's values on the day: `docker-compose.prod.yml`'s fallbacks for the link and
  cluster pairs, T, K, batch size and the confidence floor, with `LINK_RULE_REJECT_MODE` as
  production has it.
- **New prompts live with the harness,** not in `src/upmovies/`. A split that needs a
  different link or cluster prompt builds it in the script from the production builders'
  parts. No file under `src/upmovies/` changes except `link/metrics.py`.
- **Hold-out guard.** The harness exits non-zero for any window reaching 2026-12-07 00:00 UTC
  or later unless given `--hold-out`. NEU-3037 never passes it.
- **Not replayed:** summarize, resolve, zero-candidate stories (ADR-0009 stands, and
  retrieval's T and K are not varied), and the rule audit sample.
- **Known approximations,** the same for every arrangement and listed in each doc: catalog
  state read by `apply_cluster_decisions` is today's, not the day's; an existing event's
  `occurred_at` is today's value; one replayed day stands for that day's several runs; catalog
  events carded during the window are deleted by the rewind and not recreated; an event
  created before the window keeps what the window did to it since (a `subject_key` extended,
  a confidence raised, a `superseded` status). Added by NEU-3036's review.
- **A story replays on the day production's link run judged it** (`linked_at`), clamped into
  the window, with that day's catalog and date, and only if published within
  `LINK_RECENCY_DAYS` of that run, as production selects it. Added by NEU-3036's review.
- **Sanity check, reported and not gated:** for one training week, how many of `today`'s
  replayed link verdicts match production's stored verdicts.

## Training data

- **Training weeks:** production stories with a candidate set fetched from 2026-11-09 00:00
  UTC to 2026-12-07 00:00 UTC, about 6,900.
- **The labeller is Sonnet 5.5,** with a labelling prompt of its own that answers film and
  news value separately and applies no confidence floor. Stories the frozen reject rule
  rejects are not sent and are labelled not should-publish (its link survival was 0.997,
  ADR-0033).
- **The labeller is checked against the fixture first.** On the fixture's hand labels its
  should-publish precision and recall must both be at least 0.85. The labelling prompt may be
  revised against the fixture to get there. If it cannot, stop and ask Tom before labelling
  anything.
- **Event labels** on the training weeks come from the same labeller, grouping each film's
  should-publish stories, as `propose_event_groups.py` does for the fixture.
- **Span labels** for a fine-tuned tagger, if triggered, are derived: the labelled film's
  title found in the story's text, plus Haiku 5.5's extraction for titles of other films.
- These are model labels. Nothing judged on them is evidence, and no figure from the training
  weeks appears in NEU-3038's verdict.

## Arrangements

What may be combined in exploration:

| Job | Options |
|---|---|
| Split | `today` (fused link and news), `gate>link`, `identity>cluster-news` |
| Rejecters | the reject rule; no title span; the news-value classifier |
| Candidate set | as retrieved; pruned by title span; re-ranked and cut by the ranker |
| Hints to the model | none; untracked-film flag |
| News gate, where the split has one | the news-value classifier; DeepSeek V4-Flash; Haiku 5.5 |
| Link or identity call | DeepSeek V4-Flash; Haiku 5.5; Sonnet 5.5 |
| Cluster call | Opus 5.5 (production); Haiku 5.5 and Sonnet 5.5 where the split changes its job |
| A decider that links with no model | allowed (D-3031.1), if one emerges from the ranker or tagger |

Effort stays unset on every Claude call, as benchmarked in NEU-3012.

## Exploration

NEU-3037, on the training weeks only.

- Cheapest first. Pre-model steps with no model call are explored over all four weeks. A
  model costlier than Haiku 5.5 is explored on one training week, and only behind a rejecter
  or a pruned candidate set.
- Each arrangement is scored with the event scorer against the model-labelled true events.
- The output is `docs/measurements/<date>-neu-3037-exploration.md`: the labeller check, the
  tagger comparison and whether fine-tuning was triggered, every arrangement's score and
  spend, and the shortlist.
- **The shortlist** is at most five arrangements. Each is named with its exact configuration
  (steps, prompts by file and commit, models, thresholds) and its projected monthly cost
  (D-3031.13). It is committed before any `--hold-out` run. An arrangement not on it is never
  read on the hold-out.

## The hold-out

NEU-3038.

1. `task db:refresh`, then fix the window (D-3031.3) and record its story count.
2. Replay `today` three times and each shortlisted arrangement with `--hold-out`. A
   shortlisted arrangement runs three times where the spend cap allows and once otherwise,
   and the doc says which.
3. Label the pool ([Labels](#labels)).
4. Score every run and apply [The adoption rule](#the-adoption-rule).

The hold-out is read once. If a run fails for a reason outside the arrangement (a provider
error, a billing failure), that run is repeated and the doc says so, as NEU-3012 did.

## Labels

- **Proposals.** Opus 5.5 proposes film, production news and event for every hold-out story,
  with the labelling prompt of [Training data](#training-data).
- **The pool** is every story that any hold-out run publishes or that Opus proposes as
  should-publish, plus a random 200 of the remaining stories, drawn with a fixed seed.
- **The review page** shows each pooled story with its candidates and Opus's proposal. It
  does not show which arrangement published it. Tom rules on every story: the film or none,
  production news or not, and the event it belongs to among that film's stories. Rulings
  download as JSON and are committed under `tests/fixtures/link/`.
- **True events** are built from the rulings alone. A should-publish story found in the
  random 200 joins the true events like any other.
- **Reported beside the result:** Opus's agreement with the rulings, and how many of the
  random 200 should publish, which estimates what every arrangement and Opus missed.

## The adoption rule

Fixed here, before any run. Let *spread* be the highest minus the lowest event F1 of
`today`'s three hold-out runs.

An arrangement **qualifies** when both hold:

1. its lowest run's event F1, minus the mean event F1 of `today`'s three runs, is greater
   than *spread*;
2. its lowest run's event recall is no more than 0.03 below the mean event recall of
   `today`'s three runs.

Among qualifying arrangements the highest event F1 is adopted. If two are within *spread* of
each other, the one with the lower projected monthly cost is adopted. If none qualifies, the
doc says none beat `today`.

"Adopt" is the doc's recommendation. Shipping it is a follow-up ticket.

## Spend

$120 for the spike, counted from the recorded cost of every call.

| Use | Estimate |
|---|---|
| Opus 5.5 proposals on the hold-out, up to 3,000 stories | up to $60 |
| Sonnet 5.5 training labels, with rule-rejected stories skipped | about $30 |
| Exploration and hold-out arms | about $30 |

The estimates scale NEU-3012's link costs and are not measured for these prompts. Each
measurement doc states spend so far. If the next step would pass the cap, stop and ask Tom
rather than run it.

## Tests

- Unit tests for the event scorer (NEU-3036): a right event, a non-news event, a wrong-film
  event, a duplicate, a merge, and a true event nobody published.
- A unit test for the hold-out guard's date check.
- `ml/` carries its own tests for its file contract, run in its own container. `task test`
  never collects them.
- `task test`, `task lint` and `task typecheck` pass on every PR.

## Acceptance criteria

NEU-3031 is done when NEU-3036, NEU-3037 and NEU-3038 are done. Each child's Definition of
done is on its ticket, and every box there is checked in one sitting. In sum:

- NEU-3036: the scorer is unit-tested; `today` replays a training day; the guard refuses the
  hold-out; the `upmovies` database is unchanged by a replay.
- NEU-3037: the exploration doc exists with the labeller check, the tagger comparison, every
  explored arrangement's score and spend, and a shortlist of at most five affordable
  arrangements; no `--hold-out` run was made.
- NEU-3038: the end-to-end doc gives each run's event precision, recall and F1 and cost, the
  rulings reproduce its figures, it names the arrangement to adopt or says none, and ADR-0033
  carries the outcome.

## Manual steps

- **NEU-3038:** Tom rules on every story on the hold-out review page, roughly 450 rulings per
  week of stories, and downloads the rulings file.
- **NEU-3037, only if the labeller misses its bar:** Tom decides how to proceed.
- **Any ticket, only if the spend cap would be passed:** Tom decides whether to raise it.

## Out of scope

- Shipping any routing or pipeline change. That is a follow-up ticket once NEU-3038 has a
  result.
- Any change under `src/upmovies/` other than the event scorer in `link/metrics.py`.
- One call per film and day (D-3031.6).
- Judging summaries, and replaying the summarize and resolve stages.
- Retrieval itself: T, K, the zero-candidate rejection (ADR-0009) and embeddings (ADR-0008).
- A second reading of the hold-out.
- Re-labelling the fixture. The ticket's proposal to have a model re-check fixture labels is
  replaced by the labeller check against the fixture and by Tom's rulings on the hold-out.
- A validation ticket. Nothing here waits on a schedule or a soak.
