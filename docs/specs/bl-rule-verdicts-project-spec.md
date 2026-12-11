# bl: Rule Verdicts — project spec

**Linear project:** bl: Rule Verdicts (P-NEU-136) · initiative backlotter · team Neuroticsasquatch
**Repo:** `backlotter`.
**Decisions recorded:** ADR-0033, the M1 gate (2026-12-11): the reject side passed, the link side failed, M4 does not open. Vocabulary in `CONTEXT.md` (*Link verdict*, *Rule verdict*, *Model verdict*, *Undecided*, *Identity*, *News value*).
**Written:** 2026-12-10, from the `/projectit` grilling session. **Verified against:** `main` @ 56e22cf and a local database copy refreshed from production through 2026-12-04.
**Source:** the Claude doc *NER vs LLM for Backlotter entity linking and clustering* (2026-12-10). §3.1 lists which of its proposals were already built or decided against.

Every ticket in the project is implemented from this spec plus its milestone's shared
contracts, unless it is labelled `planit`.

## 1. Purpose

Every story with a candidate set goes to the link model. Over 2026-11-04 → 12-04 the model
rejected 85.6% of stories as `no-match` and linked 8.8%. The same story can get a different
verdict on a different run, and a verdict carries no reason beyond a one-word note.

The project finds out how many of those verdicts a deterministic rule can reach, and builds
the rule only where it is measurably as good as the model. The goal is determinism and
inspectability. It is not cost: all four LLM stages together cost about $4 in those 30 days
(§3.3).

It is measure-first. M1 costs no model tokens and changes nothing in production. Everything
after M1 is gated on M1's numbers.

## 2. Scope

**In scope**

- An offline measurement of a string-matching rule against production model verdicts.
- A review page for hand adjudication of every held-out disagreement.
- An ADR recording the result, whichever way it goes.
- For each side of the rule that passes: a shadow period, then a cutover behind a flag.
- A stored reason on each story a rule decided.
- A standing audit sample that keeps comparing the rule with the model after cutover.
- A NER model, as a gated later milestone (§4.10).

**Done when**

- The measurement note and the ADR are merged, with the gate numbers for both sides.
- Each side that passed is `on` in production, or its tickets are cancelled with the reason
  in the ADR.
- For each side that is `on`: a rule-decided story shows who decided it and on what evidence,
  and the audit agreement appears on the run's health row.
- The NER milestone is either closed by the undecided-sample test or carried through.

**Not in scope**

- Clustering, attach and event classification. They stay with the model (ADR-0004,
  reaffirmed 2026-12-02).
- Replacing mention extraction. The cluster call keeps it (RV-15).
- Embeddings, a vector store or `pg_trgm` retrieval (ADR-0008).
- Any change to candidate retrieval: T, K, the index or its normalization.
- Moving news-value judgement to the cluster stage. That would be a later decision with its
  own measurement (RV-3).
- An admin page for rule verdicts (RV-12).
- Fetching article bodies. The rule reads what the model reads: headline and dek.
- A backfill of who decided past stories.
- A new hand-labeled gold fixture.

## 3. Where things stand (verified 2026-12-10)

### 3.1 The source doc against the repo

| The doc proposes | State today |
|---|---|
| Remove the ~51k-token catalog prefix by candidate retrieval | Done 2026-08-08. Retrieval is lexical only (ADR-0008); the roster path is deleted (NEU-1004). |
| A TMDB title gazetteer | Exists in effect: `link/retrieval/index.py` builds an in-memory token index plus squash-fold over titles and alternative titles once per run. |
| Link people by name and co-mentioned film, model for the residue | Exists: `link/resolve/` scores deterministically and asks a closed-set tiebreak for a band meant to be ≤10% of mentions. |
| Embedding clustering with an event-type feature | Cancelled (ADR-0004). Re-measured and reaffirmed 2026-12-02 (NEU-1091). |
| A long-lived NER worker as its own Coolify resource, with a Postgres queue | Conflicts with ADR-0031: Prefect starts every job on `backlotter-worker`. |
| A labeled eval set | Exists: `tests/fixtures/link/validation_set.json`, pinned to 2026-08-08, with `scripts/validate_linking.py`. |
| LLM spend about $9 a month | About $4 a month (§3.3). |

What is new in the doc, and what this project takes up: link verdicts reached without the
model, and a NER model as a possible later input to that.

### 3.2 The link stage

- `link/pipeline.py` selects `pending` stories inside `LINK_RECENCY_DAYS` (4), retrieves a
  candidate set for each, and sends batches of 20 to the model.
- Retrieval runs at T=0.5, K=47 (`config.py`). The zero-candidate rate at that point is 0.2%
  (`link/retrieval/health.py`).
- A story with no candidates is rejected with `link_note = no-candidates` and no model call
  (ADR-0009). It is kept out of `StageCounts.processed`.
- The model returns, per story: a candidate index or null, a confidence, a reason (`about`,
  `mention`, `no-match`, `not-news`) and a not-news category. A link needs `about` and a
  confidence at or above `LINK_CONFIDENCE_FLOOR` (0.7).
- The model reads the headline and a dek cut to 500 characters (`story_dek`). No article
  body is fetched anywhere in the pipeline.
- Each candidate is rendered with its title, year, genres, overview, director, the first
  three billed cast and its collection. `IndexedFilm` carries `director` and `cast` already.
- `build_candidate_index(session, as_of=...)` rebuilds the active set as of a past date.
- The cluster stage can reject a linked story afterwards (`off-topic`, `stale-stage:*`,
  `release-date-unchanged`, `casting-recorded`). It nulls the story's `film_id` when it does.

### 3.3 The numbers (local copy of production, 2026-11-04 → 12-04)

Link outcomes over 7,573 stories:

| `link_status` | `link_note` | Stories | Share |
|---|---|---|---|
| rejected | `no-match` | 6,483 | 85.6% |
| linked | (none) | 663 | 8.8% |
| rejected | `not-news:*` | 163 | 2.2% |
| rejected | `mention` | 123 | 1.6% |
| rejected | `off-topic` (cluster stage) | 76 | 1.0% |
| rejected | `stale-stage:*` (cluster stage) | 52 | 0.7% |
| rejected | other | 13 | 0.2% |

Of the stories where the model found a tracked film (linked, `not-news` or `mention`), 286 of
949 (30%) were declined on news value.

Cost by stage over 31 runs, all on DeepInfra:

| Stage | Model | Input tokens | Cost |
|---|---|---|---|
| link | DeepSeek-V4-Flash | 26.4M | $2.47 |
| cluster | DeepSeek-V4-Pro | 0.5M | $1.43 |
| resolve | DeepSeek-V4-Pro | 0.07M | $0.10 |
| summarize | DeepSeek-V4-Flash | 0.2M | $0.02 |

The catalog holds 13,107 films, about 10x its August size.

### 3.4 Precedents this design reuses

- `scripts/tune_retrieval.py`: an offline replay of production stories against the retrieval
  index, costing no tokens, run against a `task db:refresh` copy.
- `scripts/build_review_html.py`: a self-contained HTML review page with localStorage
  autosave and a download button.
- `link/validation.py` `films_ingested_after`: neutralizes picks of films the catalog gained
  after a pinned date.
- `ingest.run_retrieval_health` and `link/retrieval/health.py`: one health row per run, a
  soft breach that logs and a hard breach that finalizes the run `failed`.
- The Candidate Retrieval cutover (ADR-0011): shadow on live runs, hand adjudication of every
  miss, then a flag.
- `docs/measurements/`: dated measurement notes named for their ticket.

## 4. Design

### 4.1 Vocabulary

`CONTEXT.md` defines the terms. In short:

- **Link verdict**: the link stage's answer for one story, a link to one film or a rejection.
- **Rule verdict**: a link verdict reached with no model call. It is a **rule link** or a
  **rule rejection**. The zero-candidate rejection is the first rule rejection.
- **Model verdict**: a link verdict the model reached.
- **Undecided**: a story the rule leaves to the model.
- **Identity**: which film a story is about. **News value**: whether it reports something
  new about that film's production. A link needs both.

The two halves of the rule are called the **link side** and the **reject side** below.

### 4.2 The rule

One pure function, no I/O, in `src/upmovies/link/rule.py`:

```python
def decide(headline: str, dek: str, candidates: CandidateSet) -> RuleVerdict: ...

@dataclass(frozen=True)
class RuleVerdict:
    outcome: Literal["link", "reject", "undecided"]
    film_id: UUID | None      # set only when outcome == "link"
    rule: str                 # the name of the rule that fired, e.g. "title+person"
    evidence: dict[str, Any]  # e.g. {"title": "...", "person": "..."}
```

The harness in M1 imports this function. The pipeline in M2 and M3 calls the same one. The
path that is measured is the path that ships.

Two matchers, both over the text the model reads (`headline` plus `story_dek`), normalized
with `link.retrieval.normalize.significant_tokens`:

- **Title phrase match**: a candidate's primary, original or alternative title appears as a
  contiguous run of its significant tokens.
- **Person match**: the candidate's director, or one of the billed cast `IndexedFilm`
  carries, appears as a contiguous run of the full name's tokens.

The starting rule, which M1 tunes:

1. **Rule link** when exactly one candidate has a title phrase match, that candidate also
   has a person match, and no other candidate has a title phrase match.
2. **Rule rejection** when no candidate has a title phrase match, no candidate has a person
   match, and no candidate carries a placeholder title (`IndexedFilm.is_placeholder`).
3. **Undecided** otherwise.

A title of one significant token (*Heat*, *Weapons*) counts as a title phrase match. That
blocks a rule rejection, and it cannot produce a rule link without the person match.

Tuning may change the matchers, add news-value patterns to the link side, or widen the
credits the index carries. It may not read anything the model does not read, and it may not
call a model.

### 4.3 The measurement harness

`scripts/measure_rule_verdicts.py`, run in the container against a database refreshed with
`task db:refresh`. The user runs the refresh. It costs no model tokens.

- **Window:** the 13 complete weeks (Monday to Sunday, UTC, by `fetched_at`) before the
  refresh. Weeks 1–9 are the **tuning set**. Weeks 10–13 are the **hold-out** (RV-6).
- **Population:** stories with a model verdict, read from the stored columns:

  | Stored state | Model verdict |
  |---|---|
  | `linked`, `film_id` set | link to that film |
  | `rejected` with `no-match`, `mention`, `not-news:*` or `below-floor` | rejection |
  | `rejected` with `off-topic`, `stale-stage:*`, `release-date-unchanged`, `release-date-restated`, `release-date-uncorroborated` or `casting-recorded` | excluded: the model linked it, but the cluster stage nulled `film_id` |
  | `rejected` with `manual-unlink` | excluded: the model linked it, but an admin unlinked it and nulled `film_id` |
  | `rejected` with `no-candidates`, `no-decision` or `out-of-list`, or `pending` | excluded: no model verdict (`out-of-list` is the model answering with a number that names none of the offered films) |
  | any other note | excluded: unrecognized, reported as such rather than guessed at |

  Excluded stories are counted and reported, never scored.
- **Candidates** are recomputed per story at the production T and K, from the catalog the
  link stage offered: an index built with `as_of` set to the day the story was linked
  (`linked_at`), with film status and release date rewound from `catalog.film_field_change`
  to that day's first `linked_at` (`history_at`), the start of its link run, which an admin
  unlink does not count toward. One index per distinct day. Films whose `created_at` is at or
  after that instant are dropped from the set, as `films_ingested_after` does.
  Amended by NEU-2949: indexed as of `fetched_at` with today's statuses, 396 of the tuning
  set's 1,183 model links named a film the replay never offered. The measurement note
  breaks down what each part of the amendment recovered.
- **Hold-out discipline:** the script has a `--split tuning|holdout` flag. The hold-out is
  run once the rule is frozen. The commit that freezes the rule is named in the measurement
  note. A rule change after the hold-out has been read voids the result, and the window
  moves forward to fresh weeks.
- **Output:** a markdown report with a rule × model confusion table and the figures in §4.4,
  `disagreements.json` for the review page, and `undecided_sample.json` (§4.6).

A known limit: the model saw the candidate set of its day, at that day's T and K. The replay
shows the rule today's selection. Adjudication absorbs the difference. The catalog itself is
rewound (above), except for config drift such as which statuses were admitted, which no
history records.

### 4.4 Scoring and the bars

**Truth** for a hold-out story is the model verdict, unless adjudication overruled it. A
story the rule and the model agree on is taken as correct. Every hold-out story where the
rule decided (link or reject) and the model verdict differs, in outcome or in film, is a
**disagreement** and gets a ruling (§4.5).

Reject side (RV-8):

- **Link survival** = 1 − (true links the rule rejected ÷ true links). Bar: **≥ 0.99**.
- **Coverage** = true rejections the rule rejected ÷ true rejections. Bar: **≥ 0.50**.

Link side (RV-3, RV-8):

- **Identity precision** = rule links naming the story's true film, whatever its news value
  ÷ rule links. Reported, not gated.
- **Full precision** = rule links that are true links to that film ÷ rule links. Bar:
  **≥ 0.98**.
- **Coverage** = true links the rule linked correctly ÷ true links. Bar: **≥ 0.50**.

Both sides:

- **Decided share** = stories the rule decided (link or reject) ÷ stories scored. Reported,
  not gated. It is the project's own question, how many verdicts a rule can reach.

A side passes only when it clears both of its bars on the hold-out. The two sides pass or
fail independently (RV-2, RV-9). Each figure is reported with its numerator and denominator.

The fixture runs as a secondary check: the frozen rule is scored against
`validation_set.json` at its pinned date and the same figures are reported. It does not
gate.

### 4.5 Adjudication

`scripts/build_rule_verdict_review.py` turns `disagreements.json` into one self-contained
HTML page, after `build_review_html.py`.

Each row shows the headline, dek, source, date and URL, the candidates offered (title, year,
director, cast), the rule's outcome and evidence, and the model's verdict, note and
confidence. The user rules on each:

- **truth**: link to one of the candidates, or reject;
- **identity** (when the truth is reject but the story is about a candidate): which film;
- an optional note.

Rulings autosave to localStorage and download as `rulings.json`. The harness takes
`--rulings` and scores the bars. The rulings are committed to
`tests/fixtures/link/rule_verdict_rulings.json`, so the gate numbers can be recomputed. The
user rules on all of them, not a sample (RV-7).

### 4.6 The undecided sample

The harness draws 100 hold-out stories the frozen rule left undecided, with a fixed seed.
They appear on the review page in their own section. For each, the user answers one
question: would this story become decidable if the rule also had the person and organisation
names in its text that the catalog does not hold?

The NER milestone opens only if the answer is yes for **at least 25** (RV-13).

### 4.7 The gate

One ticket closes M1. It produces:

- `docs/measurements/<date>-<ticket>-rule-verdicts.md`: the window, the frozen rule and its
  commit, the confusion table, the four gated figures and two reported ones, the excluded
  counts, the fixture check and the undecided-sample count.
- An ADR recording the numbers and the decision for each side, with its number taken at
  writing time. It states what would justify re-opening a side that failed.
- A note on the Linear project naming which of M2, M3 and M4 proceed. The user cancels the
  tickets of a milestone that does not.

Build whichever side passes. Close the other (RV-9).

### 4.8 Storing a rule verdict

Two nullable columns on `news.story`, added model first, then one expand-only migration
(RV-12):

- `link_decided_by TEXT NULL`, check-constrained to `'rule'` or `'model'`. NULL on every
  story decided before this ships. No backfill.
- `link_rule JSONB NULL`: `{"outcome", "film_id", "rule", "evidence"}` as `decide` returned
  it, plus an `"audit"` key when the story was audited (§4.9).

Written for every story the link stage decides once the columns exist:

- a model verdict sets `link_decided_by = 'model'`;
- a zero-candidate rejection sets `link_decided_by = 'rule'` and
  `link_rule = {"outcome": "reject", "rule": "no-candidates"}`. Its `link_note` is unchanged;
- in shadow, `link_rule` holds what the rule would have decided and `link_decided_by` stays
  `'model'`.

A rule verdict in `on` mode writes:

| | Rule link | Rule rejection |
|---|---|---|
| `link_status` | `linked` | `rejected` |
| `film_id` | the film | NULL |
| `link_confidence` | NULL | NULL |
| `link_note` | NULL | `rule-reject:<rule name>` |
| `link_decided_by` | `rule` | `rule` |

`link_confidence` is NULL on a rule link because the rule has no probability to report. The
confidence floor applies to model verdicts only.

### 4.9 Shadow, cutover and the audit sample

One setting, for the reject side: `LINK_RULE_REJECT_MODE`, `off | shadow | on`, default
`off`. ADR-0033 closed the link side, so no link-side setting exists (NEU-2952). A rule link
is still stored in `link_rule` as `decide` returned it, for information only. Nothing acts on
it, and it never skips the model.

- **`shadow`**: the rule runs on every story with a candidate set and its verdict is stored
  (§4.8). The model decides every story as today.
- **`on`**: a story the rule rejects skips the model. Undecided stories, and stories the rule
  would link, go to the model as today (NEU-2956). A rule rejection commits before the model
  call; the health row counts it on the rule's side and in no agreement figure.

One health row per link run, `ingest.run_rule_verdict_health`, after `run_retrieval_health`:
stories the rule saw, rule links, rule rejections, undecided, and, for stories that have
both verdicts, agreements and disagreements per side. The link-side counts are information
only. The row is written whenever the mode is not `off`, and the write never raises.

The row counts the stories `decide` ran on (NEU-2953). A zero-candidate rejection is a rule
rejection, but it is not in the row's `rule_rejections`: no model sees it, so it has no
agreement to count, and `run_retrieval_health` already counts it. A story the model returned
no answer for (`no-decision`) counts on its rule side but not in agreement, because the model
did not judge it.

**Rule verdicts stay out of `StageCounts.processed`**, as zero-candidate rejections do
(ADR-0009). A provider outage must not finalize `succeeded` because a rule disposed of
stories.

**Cutover (RV-10).** The reject side moves from `shadow` to `on` when:

1. it has run in shadow for at least 14 consecutive daily runs;
2. over those runs it clears the same two bars as §4.4, with every disagreement adjudicated
   on the same review page. `scripts/score_rule_shadow.py` reads the stored verdicts.

The flip is an environment change the user makes on the `backlotter-worker` resource, which
runs the scheduled link job, and on the API resource, which runs link runs started from
`/admin/ingest`. It is a manual step on the cutover ticket.

**Audit sample (RV-11).** While the reject side is `on`, each run also sends a random share
of its rule rejections to the model, `LINK_RULE_AUDIT_RATE` (default 0.05). The rule
verdict stands. The model's answer is stored under `link_rule.audit` and tallied on the
health row.

Audit agreement is read over the trailing 7 days, because 5% of a day is about a dozen
stories:

- **Soft breach**: agreement below 0.97 with at least 50 audited stories. Logged.
- **Hard breach**: agreement below 0.90 with at least 50 audited stories. The run finalizes
  `failed`, which stops the daily chain and pings the deadman. It is a collapse detector,
  like the zero-candidate ceiling.

Both thresholds and the minimum are settings.

### 4.10 The NER milestone (gated)

Opens only on the undecided-sample test (§4.6). Its tickets are labelled `planit`, because
they depend on what M1 finds.

**Offline evaluation first.** A separate uv project, `ner/`, with its own `pyproject.toml`
and lockfile. It never enters the app image or `/opt/prefect-venv`. It evaluates spaCy
`en_core_web_trf` and GLiNER on the hold-out's headlines and deks:

- whether features built from their spans (for example, a person named in the story who is
  credited on no candidate) let the rule decide more of the undecided stories at the bars
  in §4.4;
- for information only, how their person and organisation names compare with the cluster
  stage's stored mentions (RV-15).

**Then production, if the evaluation is positive (RV-14).** A Prefect batch step ahead of
the link stage: its own image built from `ner/`, started by Prefect, loading the model once,
processing that run's pending stories and exiting. No long-lived worker and no queue. It
needs an ADR amending ADR-0004's consequence that no ML runtime enters the codebase.

## 5. Decisions (from the interview, 2026-12-10)

| # | Decision |
|---|---|
| RV-1 | The goal is determinism and inspectability of link verdicts. Cost is not the argument. |
| RV-2 | The rule answers rule link, rule rejection or undecided. The two sides are scored and built independently. |
| RV-3 | The link side is scored on identity and on the full verdict, and gated on the full verdict. Handing news value to the cluster stage is out of scope. |
| RV-4 | The measurement and the first build use catalog string matching only. No ML runtime. |
| RV-5 | Labels are production model verdicts over 13 weeks. The fixture is a secondary check. |
| RV-6 | Tune on weeks 1–9. Report the gate numbers on weeks 10–13 only. |
| RV-7 | The user rules on every held-out disagreement, on a generated review page. |
| RV-8 | Bars: link survival ≥ 0.99 and coverage ≥ 0.50 on the reject side; full precision ≥ 0.98 and coverage ≥ 0.50 on the link side. |
| RV-9 | Build whichever side passes and close the other. An ADR records the numbers either way. |
| RV-10 | A passing side runs in shadow for at least 14 daily runs, then cuts over behind its own flag on the same bars. |
| RV-11 | After cutover, about 5% of rule verdicts are still sent to the model. Agreement has a soft and a hard breach. |
| RV-12 | Who decided, which rule fired and its evidence are stored on the story. No admin page. |
| RV-13 | The NER milestone opens only if at least 25 of 100 sampled undecided stories would become decidable with person and organisation spans. |
| RV-14 | NER goes from offline evaluation through to production if positive, as a Prefect batch step with its own uv project and image. |
| RV-15 | Mention extraction stays with the cluster call. If NER opens, its names are compared with the stored mentions for information only. |
| RV-16 | Vocabulary: link verdict, rule verdict (rule link, rule rejection), model verdict, undecided, identity, news value. |

Rejected along the way: an auto-link tier alone (it can touch at most 9% of verdicts); a
fresh gold set (13 weeks of adjudicated production verdicts are larger and current); fixing
the rule before seeing data (clean, but probably naive); a long-lived NER worker with a
Postgres queue (ADR-0031).

## 6. Milestones and tickets

Gating is by hand. Linear's blockers cannot say "only if the reject side passed", so NEU-2950
names which of M2, M3 and M4 proceed, and the user cancels the tickets of a milestone that
does not. The milestones' shared contracts are on the milestones in Linear.

### M1 — Measure the rule

Story NEU-2942. No model tokens, no production change.

| Ticket | Title | Blocked by |
|---|---|---|
| NEU-2946 | Add the rule function and its title and person matchers | none |
| NEU-2947 | Build the rule-verdict measurement harness | NEU-2946 |
| NEU-2948 | Build the review page for rule-verdict disagreements | NEU-2947 |
| NEU-2949 | Tune the rule on the tuning set and freeze it | NEU-2947 |
| NEU-2950 | Run the hold-out, adjudicate, and record the gate in an ADR | NEU-2948, NEU-2949 |

### M2 — Store and shadow rule verdicts

Story NEU-2943. Proceeds only if at least one side passed M1.

| Ticket | Title | Blocked by |
|---|---|---|
| NEU-2951 | Record who decided each link verdict | NEU-2950 |
| NEU-2952 | Run the rule in shadow in the link pipeline | NEU-2951 |
| NEU-2953 | Write a rule-verdict health row per link run | NEU-2952 |
| NEU-2954 | Score shadow rule verdicts against the model | NEU-2952 |
| NEU-2955 | Document the rule-verdict modes and enable shadow in production | NEU-2953 |

### M3 — Cutover and audit

Story NEU-2944. Each side cuts over only on its own shadow result.

| Ticket | Title | Blocked by |
|---|---|---|
| NEU-2956 | Let a rule verdict skip the model when its side is on | NEU-2952 |
| NEU-2957 | Audit a sample of rule verdicts and breach on disagreement | NEU-2956, NEU-2953 |
| NEU-2958 | Cut over the reject side | NEU-2957, NEU-2954, NEU-2955 |
| NEU-2959 | Cut over the link side | NEU-2957, NEU-2954, NEU-2955 |

### M4 — NER (gated)

Story NEU-2945. Opens only on the undecided-sample test (§4.6). Every ticket is labelled
`planit`.

| Ticket | Title | Blocked by |
|---|---|---|
| NEU-2960 | Evaluate NER spans offline against the undecided stories | NEU-2950 |
| NEU-2961 | Run NER as a Prefect batch step ahead of the link stage | NEU-2960 |
| NEU-2962 | Feed NER spans into the rule and re-measure | NEU-2961 |

## 7. Open items (not blocking)

- The threshold that makes the NER offline evaluation "positive". Set when M4 is planned.
- Whether a rule link's NULL `link_confidence` troubles any reader of that column. The M2/M3
  storage ticket checks.
- Whether the index should carry more credits than a director and three cast for the person
  match. M1 tuning answers it.
