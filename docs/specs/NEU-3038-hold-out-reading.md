# NEU-3038 — Read the hold-out once and record which arrangement to adopt

**Ticket:** NEU-3038 · **Parent:** NEU-3031 · **Blocked by:** NEU-3037 (done), NEU-3039 (done) ·
**Blocks:** NEU-3040, NEU-3045, NEU-3046 ·
**Parent spec:** `NEU-3031-end-to-end-split-spike.md` § *The hold-out*, § *Labels*, § *The
adoption rule* ·
**Builds on:** `../measurements/2026-12-14-neu-3039-taggers-and-people.md` § *The shortlist*,
§ *What NEU-3038 needs* ·
**ADRs:** `../adr/0033-a-rule-may-reject-a-story-only-the-model-links-one.md`

Written by `/personal:planit NEU-3038` on 2026-12-14, from an interview with Tom. Where this
file and the ticket's description differ, this file governs. Where it and the parent spec
differ, see [Amendments to the parent spec](#amendments-to-the-parent-spec).

## Problem

The shortlist was picked on model-labelled weeks, which is not evidence. Whether any
arrangement beats today's pipeline is unknown until `today` and the shortlist are read on
stories nobody tuned on, against labels Tom has ruled on.

The parent spec fixes the rules of that reading. It was written before NEU-3037 and NEU-3039
ran, so it does not say how Tom rules on events, what tooling the reading needs, or what is
committed. NEU-3045 and NEU-3046 have since been planned on `ml/`, which the parent spec
tells this ticket to remove.

## Facts checked on 2026-12-14

- **The shortlist is confirmed.** `news-ranker-haiku`, `identity>cluster-news-sonnet`,
  `gate>link-haiku`, `news-ranker-hint`, `identity>cluster-news` (NEU-3039's doc, § *The
  shortlist*). Each is a row of `EXPLORED` or `EXPLORED_3039` in
  `scripts/replay_arrangement.py`.
- **The frozen models are named by SHA-256** in NEU-3039's doc, § *What NEU-3038 needs*: the
  tagger `ft/gliner-news-archive`, the news classifier `ml/news.joblib` (cut-off 0.05117) and
  the ranker `rank/people.joblib` (k = 2), all under `spike-data/`.
- **Spend is $50.81 of the $120 cap,** so $69.19 is left.
- **One hold-out day has been replayed already.** NEU-3036's acceptance run was `today` on
  2026-12-07 with `--hold-out`: 298 stories, 22 published events, $0.54
  (`replays/today_2026-12-07_2026-12-08`, recorded in PR #588's description). It was never
  scored, no labels existed, and no other arrangement has read a hold-out story.
- **The hold-out tooling is missing.** `spike_export.py window` and `credits` refuse the
  hold-out with no flag to allow it. `spike_score.py replay` refuses a hold-out run.
  `spike_label.py` labels with Sonnet 5.5 only and skips rule-rejected stories. No script
  builds the pool or a review page for it.
- **The replay is ready.** `replay_arrangement.py --hold-out` exists, and a hold-out run
  never reads or writes the reply cache (`replay_cache`).
- **Review tooling to model on:** `scripts/build_rule_verdict_review.py` (rulings with
  autosave and a JSON download) and `scripts/build_eventgroup_review.py` (merge and split
  events by slug, per film).
- **`replays/` and `spike-data/` are gitignored** and live in the main checkout. A replay's
  `events.jsonl` holds film ids, titles and story URLs, and no story text. Its `replies.jsonl`
  holds raw model replies.
- **NEU-3045 and NEU-3046 work in `ml/`** and are blocked by this ticket. Both may score on
  this ticket's committed rulings, "pool stories only".
- **The Opus estimate in the parent spec is too high.** Sonnet 5.5 labelled the 7,026
  training stories for $15.45 with 20 candidates a story. At twice Sonnet's rates Opus 5.5
  costs about $4.40 per 1,000 stories. Estimated, not measured on the hold-out.

## Vocabulary

Used in this file only, as in the parent spec: **true event**, **published event**, **pool**.
`CONTEXT.md` already defines **should publish** and **arrangement**, and nothing is added.

## Decisions

**D-3038.1 — The window is fixed first and never moved.** After `task db:refresh`, the
window is `[2026-12-07, E)` in UTC days, where `E` is the UTC day of the newest story in the
refresh, so the last day in the window is whole. If that holds more than 3,000 stories with a
candidate set, `E` moves back to the last day that keeps it at or under 3,000 (D-3031.3). The
window and its story count are written to `spike-data/holdout/window.json` before any model
call. Every later step reads the window from that file.

**D-3038.2 — The 2026-12-07 acceptance run is disclosed and not used.** The hold-out still
starts on 2026-12-07. The run is listed in the doc's approximations: `today` only, unscored,
before any label existed, so it tuned nothing. It is not one of `today`'s three runs.
Rejected: starting the hold-out on 2026-12-08, which loses about 300 stories to avoid a run
that informed no decision.

**D-3038.3 — The tooling is frozen in a commit before the hold-out is read.** One PR, two
kinds of commit:

1. **The freeze commit** holds everything under [What is built](#what-is-built) with its unit
   tests. No command that reads a hold-out story runs before it exists.
2. **The reading** holds the rulings, the run outputs, the doc and the ADR note. The doc
   names the freeze commit's SHA.

A fix to frozen code after the reading starts is its own commit, and the doc lists it with
its reason. The arrangement rows and the adoption rule are never among them. Rejected: two
PRs, which adds a merge before Tom can rule. Rejected: no freeze, which leaves nothing to
show the scorer was not adjusted after the scores were seen.

**D-3038.4 — The pre-model steps are applied, never refitted.** Before use, each frozen
model's SHA-256 is checked against NEU-3039's doc. A mismatch stops the work. Then:

- `spike_export.py window --hold-out` and `credits --hold-out` export the window's rows and
  rewound credits;
- the frozen tagger tags every row, on the device the exploration used (the host's GPU, one
  job at a time), and the doc says which;
- `python -m spike_ml apply` scores the rows with the saved news classifier and the saved
  ranker, with `--credits`.

The replays read those three files through `--spans`, `--news-scores` and `--ranks`.

**D-3038.5 — `today` and all five arrangements run three times each.** Eighteen runs, with
`--hold-out`, no reply cache and rewound credits, each over the whole window.

- **Run 1 of all six comes first.** Then the cap is checked: spend so far, plus twice run 1's
  recorded cost, plus the Opus estimate (D-3038.6) if not yet spent, must be at or under
  $120. If it is, runs 2 and 3 follow. If not, stop and ask Tom (D-3031.14).
- **Configurations are the exploration's.** Each run's `summary.json` → `arrangement` block
  equals the same arrangement's block in `replays/3039/` (`today`'s in
  `replays/3039/today`). No arrangement row changes in this ticket.
- **A run that fails for a reason outside the arrangement** (a provider error, a billing
  failure) is repeated, and the doc says so (parent spec § *The hold-out*).
- **Sanity check, reported and not gated:** each `today` run's `verdict_check` against
  production's stored verdicts.

**D-3038.6 — Opus 5.5 labels every hold-out story.** The labelling prompt is NEU-3037's,
unchanged, with `--max-candidates 20`. Stories the reject rule rejects are sent too: if Opus
says one should publish, it joins the pool and Tom rules on it, so a wrong rule rejection
counts as a miss for every arrangement. `spike_label.py label` reports its projected spend
after the first 200 stories and stops if that is over $20. Rejected: skipping rule-rejected
stories as the training labeller did, which overstates recall for every arrangement.

**D-3038.7 — The pool.** Every window story that:

- is in a published event of any of the eighteen runs; or
- Opus labels should-publish; or
- is one of 200 drawn at random from the rest, with seed 3038 (all of the rest if fewer).

`spike_pool.py` writes `spike-data/holdout/pool.jsonl`, one row per story, with what put it
in the pool. Neither review page shows that.

**D-3038.8 — Pass 1: Tom rules film and production news on every pooled story.**
`scripts/build_holdout_review.py stories` builds one self-contained page, in fetch order.

- **Each story shows** its headline, dek, source, link and date; every retrieved candidate,
  in retrieval order; and Opus's proposal.
- **It does not show** which run published the story, how many did, or whether the story is
  from the random 200.
- **A story starts unruled.** One key accepts Opus's proposal. Otherwise Tom picks a
  candidate or "no tracked film", and production news or not. A note is optional.
- **Production news is ruled only where a film is.** With no tracked film a story is not
  should-publish either way.
- **The download is disabled until every story is ruled,** with a count of what is left.
  Rulings autosave to the browser's localStorage.

Rejected: Opus's proposal standing on untouched rows, which makes a skimmed story look ruled
and tilts the truth toward Opus. Rejected: hiding the proposal until ruled, which departs
from D-3031.4 and has Tom rule about 500 stories from scratch.

**D-3038.9 — Pass 2: Tom rules events on the stories he ruled should-publish.**

- `spike_label.py events` groups them per film with Opus 5.5, reading Tom's rulings as the
  labels. A few cents.
- `build_holdout_review.py events` builds a second page, by film, stories in date order,
  each with its proposed event slug. Tom merges and splits by editing slugs, as on NEU-300's
  page.
- A film with one should-publish story is one event and needs no ruling. Every other film
  needs one click confirming its groups. The download is disabled until every such film is
  confirmed.

Rejected: one page with events inline, which needs live regrouping when a story changes
film. Rejected: Opus's groups standing, which would make the judged score's truth a Claude
judge's.

**D-3038.10 — The rulings file is `tests/fixtures/link/holdout_rulings.json`.**
`spike_pool.py rulings` merges the two downloads and the pool into it. It carries the window,
the freeze commit and the seed, and one row per pooled story: URL, story id, source,
`fetched_at`, whether it is from the random 200, Opus's proposal (film, news), and Tom's
ruling (film with its TMDB id, news, should-publish, event slug, note). It carries no story
text. It does not say which run published a story: the run outputs do.

**D-3038.11 — The hold-out scorer.** `spike_score.py hold-out --rulings <file> --runs <dir>`:

- builds true events from the rulings alone (parent spec § *Labels*);
- **exits non-zero if any window story in any run's published events has no ruling,** so an
  unruled story can never count silently as wrong;
- scores each run with `compute_event_metrics`, unchanged;
- projects each arrangement's monthly cost by `projection`, on its own token counts;
- applies the adoption rule (parent spec § *The adoption rule*) as a pure function;
- reports Opus's agreement with the rulings (should-publish precision and recall, and the
  share of pooled stories where film and news both match) and how many of the random 200
  Tom ruled should-publish;
- writes `result.json`.

Every figure in the doc is read from `result.json`, the pool's size by source and the spend
included: the rulings file carries each story's `pooled_by` (never which run) and the label
spend. The scorer refuses a run over another window than the rulings', and fewer than three
`today` runs. `--reference replays/3039` checks the arrangement blocks on stderr and never
changes `result.json`.

**Reading the adoption rule, fixed at the freeze (2026-12-14).** "Its lowest run" is the
arrangement's run with the lowest event F1 (the lower recall on a tie); both tests read that
one run, its F1 and its recall. "The highest event F1" among qualifiers is that lowest-run F1.
"Within *spread*" is a difference of at most the spread; a tie on cost goes to the higher F1,
then the name. The tests are decided on unrounded scores.

**D-3038.12 — What is committed.** The rulings file; `result.json`; and for each of the
eighteen runs its `events.jsonl` (gzipped) and `summary.json`, under
`docs/measurements/<date>-neu-3038-runs/<arrangement>-<n>/`. Raw replies, exports, tags and
scores stay under the gitignored `replays/` and `spike-data/`: they hold story text.

**D-3038.13 — `ml/` stays.** This ticket never removes `ml/` or its compose service,
whatever the result. If no arrangement qualifies, this ticket creates a cleanup ticket to
remove them, blocked by NEU-3045 and NEU-3046. Every shortlisted arrangement reads the
ranker, so adopting any of them adopts an ML step and no cleanup ticket is made. Rejected:
removing `ml/` as D-3031.15 says, which would have two planned spikes restore it from git
history.

**D-3038.14 — The outcome is recorded in three places.**

- The measurement doc (below) states the arrangement to adopt, or that none beat `today`.
- ADR-0033 gains a dated note with the outcome, under its 2026-12-13 note. The ADR's
  decision is not changed here: superseding it belongs to the ticket that ships.
- If an arrangement is adopted, a follow-up ticket to ship it is created and named in the
  doc. It carries how the tagger, classifier and ranker would be deployed, which NEU-3039
  left out of scope.

ADR-0008 is untouched: the people source was not shortlisted, so the hold-out says nothing
about it.

**D-3038.15 — Spend.** $69.19 is left of the $120 cap. Estimated, not measured:

| Use | Estimate |
|---|---|
| Opus 5.5 proposals, about 2,000 stories, and the event regroup | about $10 |
| `today`, three runs | about $10 |
| The five arrangements, three runs each | about $23 |

The replay figures scale the exploration week's uncached costs ($2.94 for `today`, $7.79
for the five together). If the next step would pass the cap, stop and ask Tom.

## What is built

All of it under `scripts/`, `tests/` and `docs/`. No file under `src/upmovies/` or `ml/`
changes, and no arrangement row in `scripts/replay_arrangement.py` changes.

- **`scripts/spike_export.py`:** `--hold-out` on `window` and `credits`, passed to
  `check_window`.
- **`scripts/spike_label.py`:** `--model` on `label` and `events` (default unchanged);
  `--every` on `label`, which sends rule-rejected stories too; the stop after 200 stories
  when the projection is over `--cap`.
- **`scripts/spike_pool.py`** (new): `window` (D-3038.1), `build` (D-3038.7) and `rulings`
  (D-3038.10). The random draw is from stories with a candidate set.
- **`scripts/build_holdout_review.py`** (new): `stories` (D-3038.8) and `events` (D-3038.9).
  It reads files only, and renders story text escaped, as the rule-verdict page does.
- **`scripts/spike_score.py`:** `hold-out` (D-3038.11), with the adoption rule and the
  true-event builder as pure functions.
- **`tests/unit/scripts/`:**
  - the adoption rule: an arrangement that qualifies; one that fails on F1 by less than the
    spread; one that fails on recall; two within the spread, where the cheaper wins; none
    qualifying; a spread of zero;
  - true events from rulings: a should-publish story from the random 200 joins them; a
    story ruled no film joins none;
  - the scorer exits non-zero on a published story with no ruling;
  - the pool: the union, the same draw for the same seed, and no pooled story in the draw;
  - the review pages: no arrangement name and no pool source in the HTML, story text
    escaped, and the download disabled while a story is unruled;
  - `--hold-out` on the two exports.

## The sequence

1. Build and test the tooling. Commit it: the freeze commit (D-3038.3).
2. `task db:refresh`. Fix the window (D-3038.1).
3. Check the Anthropic key is the funded account's before any paid call.
4. Check the frozen models' checksums, export, tag and apply (D-3038.4).
5. Run 1 of `today` and the five. Check the cap. Runs 2 and 3 (D-3038.5).
6. Opus proposals (D-3038.6). Build the pool (D-3038.7) and the pass-1 page.
7. **Manual:** Tom rules pass 1 and downloads the rulings.
8. Regroup events on Tom's rulings and build the pass-2 page (D-3038.9).
9. **Manual:** Tom rules pass 2 and downloads the event rulings.
10. Merge the rulings file, score, and write `result.json` (D-3038.10, D-3038.11).
11. Write the doc and the ADR-0033 note. Create the follow-up or cleanup ticket if the result
    calls for one (D-3038.13, D-3038.14).

No score is computed before step 10: the scorer needs the rulings. Steps 5 and 6 may run in
either order.

## The measurement doc

`docs/measurements/<date>-neu-3038-end-to-end.md`, in the shape of NEU-3039's:

- **Outcome.** The arrangement to adopt by the adoption rule, or that none beat `today`,
  with the follow-up or cleanup ticket named.
- **The hold-out.** The window, its story count, the pool's size by source, and the number
  of true events.
- **Runs.** One row per run: event precision, recall and F1, published events, cost. One
  row per arrangement: lowest-run F1 and recall, and projected monthly cost. `today`'s mean
  and spread. Each arrangement's two adoption tests, pass or fail, with the numbers.
- **Labels.** Opus's agreement with the rulings, and how many of the random 200 should
  publish.
- **The sanity check.** Each `today` run's link verdicts against production's.
- **Frozen inputs.** The freeze commit, the models by checksum, and any later fix to frozen
  code with its reason.
- **Spend,** for this ticket and for the spike against $120.
- **Commands,** every one run, including each `--hold-out` command.
- **Approximations:** the replay's (parent spec § *The replay*), the rewind's (D-3039.1),
  the 2026-12-07 acceptance run (D-3038.2), Opus seeing 20 candidates where the page shows
  all of them, and the window's size (one event moves recall by about 0.014 at 70 true
  events).

## Acceptance criteria

Each is checked in one sitting. Nothing waits on a schedule. The one wait is Tom's two
ruling passes, and its direct alternative, model labels standing with no rulings, was
rejected in D-3031.4 as a Claude judge scoring Claude arms.

| Criterion | How it is checked |
|---|---|
| The doc states the window, its story count and the number of true events | Read *The hold-out*; `spike-data/holdout/window.json` and `result.json` match |
| The rulings file is committed, and the scorer reproduces every figure | `spike_score.py hold-out` on the committed rulings and run outputs writes a `result.json` with no diff from the committed one |
| The doc gives event precision, recall and F1 and cost for each of the eighteen runs, and each arrangement's projected monthly cost | Read *Runs* against `result.json` |
| The doc gives Opus's agreement with the rulings and how many of the random 200 should publish | Read *Labels* against `result.json` |
| The doc states which arrangement to adopt, or that none beat `today` | Read *Outcome*; `result.json` → `adopt` agrees |
| No arrangement changed for the reading | Each run's `summary.json` → `arrangement` equals the one in `replays/3039/` for the same name; `git diff 37e09f4 -- scripts/replay_arrangement.py` touches no arrangement row |
| The tooling was frozen before the reading | The doc names the freeze commit; `git log` shows it before the commit adding the run outputs; later commits to frozen code are listed in the doc |
| Every published story was ruled on | The scorer exits 0; its unit test covers the non-zero exit |
| The doc states this ticket's spend and the spike's total against $120 | Read *Spend* |
| ADR-0033 carries a dated note with the outcome | Read the ADR |
| If an arrangement is adopted, a follow-up ticket to ship it exists and is named in the doc | Open the ticket |
| If none is adopted, a cleanup ticket for `ml/` exists, blocked by NEU-3045 and NEU-3046 | Open the ticket |
| The app and `ml/` are untouched | `git diff main --stat -- src/upmovies ml uv.lock` is empty |
| `task test`, `task lint` and `task typecheck` pass | Run them; the pre-commit hook runs the suite |

## Manual steps

- **Pass 1:** Tom rules film and production news on every pooled story, roughly 450 to 550
  stories, and downloads the rulings.
- **Pass 2:** Tom confirms or edits the event groups of each film with more than one
  should-publish story, and downloads them.
- **Only if the cap would be passed:** Tom decides whether to raise it.
- **After merge:** NEU-3040, NEU-3045 and NEU-3046 are unblocked. `spike-data/holdout/` and
  the hold-out replays stay in the main checkout for them.

## Amendments to the parent spec

The parent spec carries a dated note pointing here. This ticket changes it in four places:

- **D-3031.15** had NEU-3038 remove `ml/` if no ML step is adopted. D-3038.13 keeps it and
  moves removal to a cleanup ticket after NEU-3045 and NEU-3046.
- **§ *The hold-out*, step 2** allowed one run of an arrangement where the cap is short.
  D-3038.5 runs three of each, and asks Tom if the cap will not cover them.
- **§ *Labels*** had one review page. D-3038.8 and D-3038.9 make it two passes, and rule
  production news only where a film is ruled.
- **§ *Spend*** estimated Opus's proposals at up to $60. D-3038.15 estimates about $10.

D-3031.3 (the window), D-3031.4 (Opus proposes, Tom rules), D-3031.12 (the adoption rule)
and D-3031.14 (the $120 cap) are unchanged.

## Out of scope

- Shipping any routing or pipeline change. That is the follow-up ticket, if one is made.
- Any change under `src/upmovies/` or `ml/`, and removing `ml/` (D-3038.13).
- A second reading of the hold-out, and any change to an arrangement after its first
  hold-out run.
- Reading the people source, the identity decider or a span step on the hold-out. None was
  shortlisted.
- Judging summaries, and replaying the summarize and resolve stages.
- Superseding ADR-0033 or ADR-0008.
- A validation ticket. Every criterion is checked in one sitting once the rulings are in.
