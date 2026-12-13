# Exploring split arrangements on the training weeks — 2026-12-13

> NEU-3037, spec `docs/specs/NEU-3031-end-to-end-split-spike.md` § *Training data*,
> § *Arrangements*, § *Exploration*. Training labels, pre-model steps and every arrangement are
> scored here on the four training weeks, 2026-11-09 to 2026-12-07. No story fetched on or after
> 2026-12-07 (the hold-out, D-3031.3) was read: no command below passes the hold-out flag,
> and the replay and the exports refuse a window that reaches it.
>
> - **Date:** 2026-12-13, in the dev containers, against the local copy of production. Its last
>   ingest run finished 2026-12-11 01:00 UTC. No `task db:refresh` during this ticket.
> - **Effort:** unset on every Claude call (`stage_settings` in `scripts/replay_arrangement.py`;
>   the labeller's gateway is built with `link_effort=None`).
> - **Data:** the exports, labels, tags and model outputs are under the gitignored
>   `spike-data/`, the replays under `replays/x-*`. None is committed: they hold story text.
> - **These are model labels.** Every training-week figure below is scored against Sonnet 5.5's
>   labels. None is evidence for NEU-3038's verdict (spec § *Training data*).

## Outcome

- **Nothing here is a decision.** These are model labels, on one exploration week for every
  arrangement that calls a model. NEU-3039 explores more taggers and TMDB's credit and franchise
  graph before NEU-3038 reads the hold-out, at Tom's request, and may revise the shortlist.
- **The labeller missed its bar.** Sonnet 5.5's should-publish precision is 0.811 and recall
  0.848 against the fixture's hand labels, under the spec's 0.85 on both. Tom waived the bar
  and the training weeks were labelled with that prompt (§ *The labeller check*).
- **Fine-tuning was triggered.** GLiNER, the better tagger as shipped, trails Haiku 5.5's title
  recall on the fixture by 0.106, over the 0.05 trigger. The fine-tuned GLiNER reaches 0.856,
  within 0.032 of the ceiling, and still leaves both span steps under the 0.99 bar on the
  fixture.
- **Two pre-model steps pass the 0.99 survival bar, two do not.** The news-value classifier
  keeps 0.9925 of should-publish stories on the training weeks and all of them on the fixture;
  the ranker's top 3 keeps the should-publish film for 0.9975 and 0.9964. With GLiNER as
  shipped, rejecting stories with no tagged title keeps 0.965 on the training weeks, and pruning
  candidates to tagged titles 0.840.
- **A Claude call that judges news value, as the link call, a gate or a cluster call told to
  judge it, raises event precision from 0.47 to 0.67–0.93 for a recall of 0.54–0.69 against
  0.76.** Event F1 goes from 0.584 to 0.655–0.721. Every arrangement explored projects under
  the $139 Anthropic headroom; the costliest is $15.94 a month (`today`).
- **A provisional shortlist of five** (§ *The shortlist*), each $6.49–$14.98 a month.
- **Spend so far: $44.00 of the $120 cap** (§ *Spend*).

## The labeller check

Sonnet 5.5 (`claude-sonnet-5-5`, effort unset) labelled every fixture story that has
candidates, through `scripts/spike_label.py label`, with the instructions in
`LABEL_INSTRUCTIONS`: production's news test and same-title traps, taken verbatim from
`src/upmovies/link/linker.py`, and two questions per story, which film it is about and whether
it is production news. A should-publish label counts as right only on the hand-labelled film.

| Run | Change | Precision | Recall | Behind the rule (P / R) | Spend |
|---|---|---|---|---|---|
| 1 | first prompt | 0.731 | 0.788 | — | $4.94 |
| 2 | candidates retrieved from the catalog as of the fixture's pin | 0.849 | 0.816 | 0.846 / 0.777 | $2.84 |
| 3 | each candidate's overview, and guidance on trailers and casting reports | **0.811** | **0.848** | 0.802 / 0.802 | $3.55 |

- Run 1's index held 11,629 films ingested after the fixture's 2026-08-08 pin, outside the hand
  labels' space; `spike_export.py fixture` drops them since.
- Run 3 is the prompt the training weeks were labelled with. It trades precision for recall,
  which is what the 0.99-survival cut-offs read. **Tom waived the 0.85 bar** for it.
- Most disagreements are news-value calls: on the stories both call about the same film, the
  news-value answers agree on 419 of 492. Six misses are stories whose film retrieval never
  offered. A handful of hand labels look wrong on reading (a story about *Lenin* labelled
  *Lenin Pandiyan*); none was changed.
- **"Behind the rule"** scores the procedure the training weeks get: a story the frozen reject
  rule rejects is labelled not should-publish without a call. On the fixture the rule rejects
  24 of the 283 should-publish stories (0.915 survival), against 0.997 on production
  (ADR-0033). The training labels inherit that loss.

### The training labels

- **Window:** stories fetched 2026-11-09 to 2026-12-07, 7,026 with candidates.
- **Rule-rejected, no call:** 3,772. **Asked:** 3,254, in batches of 10 by day, each story's
  candidate list capped at its top 20. The cap keeps 601 of the 604 films production linked in
  the window and halved the measured cost: uncapped, the lists averaged 42.7 candidates and the
  run measured $33.70, against the $13 first quoted. The capped run cost **$15.45**.
- **The cap was not run on the fixture.** The fixture check ran uncapped. The cap would bind on
  29 of the fixture's 1,175 stories and would drop no should-publish film (the deepest sits at
  20th), so the check stands for the capped procedure, but it was not re-run. A training label
  can only name a film in retrieval's top 20, which bounds the ranker's training-week recall at
  k the same way.
- **Should-publish:** 399 stories on 204 films. Against production's verdicts: 318 both
  should-publish on the same film; 289 production linked that are not should-publish (most are
  news-value: interview quotes, roundups, reactions); 81 should-publish that production did not
  link.
- **True events:** Sonnet grouped each film's should-publish stories by beat
  (`spike_label.py events`, $0.21): 263 events, 204 of them a single story.

## Taggers (D-3031.8)

Title recall: of the stories about a candidate film, the share where a tagged span names that
film's title or an alternative title (`ml/src/spike_ml/contract.py` → `span_matches`). The
fixture's population is its hand-labelled `about` stories whose film was offered (526); the
training weeks', the 399 should-publish stories. Haiku 5.5 is the ceiling
(`spike_label.py titles`, $0.07 for both).

| Tagger | Fixture recall | Spans / story | Training recall | Spans / story |
|---|---|---|---|---|
| GLiNER `urchade/gliner_medium-v2.1`, label "film title", threshold 0.5 | 0.781 | 1.16 | 0.840 | 1.39 |
| spaCy `en_core_web_trf` 3.8.0, `WORK_OF_ART` | 0.626 | 1.02 | 0.822 | 2.05 |
| GLiNER, fine-tuned | **0.856** | 1.09 | — | — |
| Haiku 5.5 (ceiling) | 0.888 | 1.04 | 0.832 | 1.34 |

- **Fine-tuning was triggered** on the fixture's hand labels: the best tagger trails the ceiling
  by 0.106. On the training weeks GLiNER matches the ceiling, but those are model labels.
- **The fine-tune** (`python -m spike_ml finetune`): GLiNER from the same checkpoint, 3 epochs,
  learning rate 5e-6 (1e-5 for the span head), focal loss, on CPU. Its span labels are derived,
  never hand-made: on the training weeks' should-publish stories, the labelled film's TMDB
  titles found in the text plus Haiku's spans; and, at Tom's request, on production's 2,182
  linked stories fetched before the training weeks (none of them the fixture's), the linked
  film's TMDB titles found in the text (`spike_export.py history`). That is 2,177 examples:
  370 from the training weeks and 1,807 from the history; a story whose labelled film is not
  named in its text is left out. Training took 1 h 48 min (819 steps). It is
  measured once, on the fixture. Its training-week recall is not reported: it was trained on
  those stories.
- **The fine-tune lifts fixture title recall from 0.781 to 0.856** with fewer spans per story
  (1.09 against 1.16), closing the gap to Haiku from 0.106 to 0.032. On the fixture's 283
  should-publish stories, the span steps improve but still fail the bar:

  | Tagger | No-span rejecter keeps | Span-prune keeps the film |
  |---|---|---|
  | GLiNER as shipped | 0.944 | 0.795 |
  | GLiNER fine-tuned | 0.986 | 0.869 |
  | Haiku 5.5 | 0.968 | 0.894 |

  The fine-tuned tagger was not replayed: no arrangement explored here reads spans except the
  untracked-film hint, which ran on the shipped GLiNER. NEU-3039 takes the fine-tuned model
  (`spike-data/ml/gliner-ft`) as its starting point.

## Pre-model steps over the four training weeks

No model call (`scripts/spike_score.py steps`). The news classifier's and the ranker's scores
are out of fold: each training week is scored by a model fitted on the other three and the
fixture, each fixture story by one fitted without its fifth (`ml/src/spike_ml/learn.py`).

**News-value classifier** (D-3031.9): TF-IDF over the headline and dek, logistic regression
(`C=4`, balanced). Word n-grams beat word-and-character n-grams on what matters, the share of
not-should-publish training stories rejected (0.530 against 0.486), and was kept.

| | Fixture | Training weeks |
|---|---|---|
| AUC | 0.854 | 0.944 |
| Cut-off keeping 0.99 of should-publish | 0.1149 | **0.0512** |
| Survival at 0.0512 | 1.000 | 0.9925 |
| Not-should-publish rejected at 0.0512 | 0.074 | 0.530 |

The cut-off is the lower of the two (D-3031.10). It takes 0.420 of the rule-undecided queue
from the model.

**Candidate ranker** (D-3031.9): logistic regression over 12 features per candidate: the
retrieval score and rank, title in the headline or the dek and its length, a tagged span naming
it, cast, director, collection and year named in the text. Recall at k is the share of
should-publish stories whose film is in the top k.

| k | Fixture: ranker | Fixture: retrieval | Training: ranker | Training: retrieval |
|---|---|---|---|---|
| 1 | 0.971 | 0.820 | 0.955 | 0.226 |
| 2 | 0.989 | 0.950 | 0.9975 | 0.386 |
| **3** | **0.996** | 0.993 | **0.9975** | 0.514 |
| 10 | 1.000 | 0.993 | 1.000 | 0.952 |

k = 3 is the smallest that keeps 0.99 on both. It cuts the candidates offered per story from
42.7 to 3.

**Every step on the training weeks' rule-undecided queue** (3,254 stories; the 399
should-publish stories are all in it, since a rule-rejected story is labelled not
should-publish):

| Step | Should-publish kept | Bar |
|---|---|---|
| Reject rule (the training labels inherit it, so 1.0 by construction) | 1.000 | — |
| News classifier at 0.0512 | 0.9925 | passes |
| Ranker top 3 (film kept) | 0.9975 | passes |
| No tagged title span (GLiNER) | 0.965 | **fails** |
| Span-prune: only films a GLiNER span names (film kept) | 0.840 | **fails** |

The two span steps were not replayed: no rejecter may lose more than 0.01 of should-publish
stories (D-3031.10), and span-pruning loses 0.16. NEU-3039 revisits them with better taggers.

## Arrangements

Each replayed on the exploration week, 2026-11-30 to 2026-12-07 (1,794 stories, 114
should-publish, 68 true events), through `scripts/replay_arrangement.py`, and scored by
`scripts/spike_score.py replay` against `today` on the same week. **Spent** is what the run
paid; **uncached** is what it would have, the reply cache reusing link verdicts and cluster
replies across arrangements (§ *Approximations*). The monthly projection scales production's
30-day cost of each stage (NEU-3012: link $2.43, cluster $15.87, summarize $0.07) by the
arrangement's uncached cost over `today`'s. That is D-3012.9's method on token counts priced
at each model's rates: on the same week, the ratio of priced token counts is the ratio of
uncached cost. Each arrangement's full configuration is its row of `EXPLORED` in
`scripts/replay_arrangement.py`.

| Arrangement | Event P | Event R | Event F1 | Story P | Story R | Stories offered | Candidates offered | Spent | Uncached | Anthropic / month |
|---|---|---|---|---|---|---|---|---|---|---|
| `today` | 0.473 | 0.765 | 0.584 | 0.505 | 0.807 | 1794 | 73,325 | $2.98 | $2.98 | $15.94 |
| `news` | 0.495 | 0.735 | 0.592 | 0.553 | 0.781 | 933 | 38,326 | $0.20 | $2.46 | $14.37 |
| `ranker` | 0.472 | 0.735 | 0.575 | 0.537 | 0.763 | 1794 | 5,381 | $0.41 | $2.29 | $14.56 |
| `news-ranker` | 0.510 | 0.735 | 0.602 | 0.559 | 0.746 | 933 | 2,799 | $0.51 | $2.13 | $13.80 |
| `news-ranker-hint` | 0.557 | 0.721 | 0.628 | 0.626 | 0.763 | 933 | 2,799 | $0.68 | $1.96 | $12.58 |
| `gate>link-classifier` | 0.469 | 0.779 | 0.586 | 0.508 | 0.789 | 933 | 2,799 | $0.93 | $2.40 | $15.53 |
| `gate>link-haiku` | 0.822 | 0.544 | 0.655 | 0.909 | 0.614 | 219 | 657 | $0.46 | $1.28 | $8.12 |
| `news-ranker-haiku` | 0.930 | 0.588 | 0.721 | 0.961 | 0.649 | 933 | 2,799 | $0.35 | $1.34 | $8.57 |
| `news-ranker-sonnet` | 0.884 | 0.559 | 0.685 | 0.947 | 0.632 | 948 | 2,844 | $1.93 | $2.87 | $15.13 |
| `identity>cluster-news` | 0.789 | 0.662 | 0.720 | 0.792 | 0.702 | 933 | 2,799 | $2.27 | $2.32 | $14.98 |
| `identity-haiku>cluster-news` | 0.788 | 0.603 | 0.683 | 0.810 | 0.675 | 933 | 2,799 | $0.78 | $2.08 | $13.49 |
| `identity>cluster-news-sonnet` | 0.671 | 0.691 | 0.681 | 0.677 | 0.737 | 933 | 2,799 | $0.98 | $1.03 | $6.49 |
| `no-span` | not replayed: the rejecter keeps 0.965 of should-publish stories (D-3031.10) | | | | | | | | | |
| `span` | not replayed: span-pruning keeps the film for 0.840 | | | | | | | | | |

- **The week is small.** 68 true events: one event found or missed moves recall by 0.015, and
  F1 differences under about 0.03 are noise.
- **Precision is the weak side of every DeepSeek link arrangement.** `today` publishes 110
  events, 52 of them true. The labels' news test is stricter than production's link call, which
  links interview quotes and roundups; the classifier and the ranker barely move it.
- **A Claude identity-and-news call, or a cluster call told to judge news value, lifts
  precision.** `news-ranker-haiku`: 0.930 for recall 0.588. `identity>cluster-news`: 0.789 for
  0.662, with DeepSeek still doing the link call. Neither is free of the labeller's bias: the
  labels are Sonnet's, and a Claude call may score well partly by agreeing with Claude. Only
  the hold-out's rulings settle it.
- **Sonnet as the link call** costs eight times Haiku's link spend for lower F1 (0.685 against
  0.721). Four of its 184 link batches failed: Sonnet wrote text after its JSON array, which
  production's parser (`_extract_json_array`) refuses, and those stories waited for the next
  day's run. It ran behind the classifier and the ranker, on one week, as the spec requires of a
  model costlier than Haiku.
- **The untracked-film hint** lifts `news-ranker` precision from 0.510 to 0.557 at recall
  0.721 against 0.735.
- **The rule was off.** Production ran the reject side off on every day of the exploration
  week, so every arrangement replays with it off (`rule_reject="as-production"`).

## The shortlist (provisional)

At most five, each under the $139 Anthropic headroom (D-3031.13), and each read on the hold-out
only if NEU-3039 leaves it on the list. `today` is replayed beside them, as the spec requires.
Chosen to cover the distinct ideas that scored, not the top five F1s: `news-ranker-sonnet` and
`identity-haiku>cluster-news` are left off because a listed arrangement beats each on both F1
and cost.

| # | Arrangement | Event F1 (P / R) | Anthropic / month | What it tests |
|---|---|---|---|---|
| 1 | `news-ranker-haiku` | 0.721 (0.930 / 0.588) | $8.57 | the fused call on Haiku 5.5, behind both pre-model steps |
| 2 | `identity>cluster-news` | 0.720 (0.789 / 0.662) | $14.98 | news value judged by the cluster call; DeepSeek keeps the link call |
| 3 | `identity>cluster-news-sonnet` | 0.681 (0.671 / 0.691) | $6.49 | the same split with cluster on Sonnet 5.5 |
| 4 | `gate>link-haiku` | 0.655 (0.822 / 0.544) | $8.12 | a Haiku news gate before an identity-only link call |
| 5 | `news-ranker-hint` | 0.628 (0.557 / 0.721) | $12.58 | no Claude in the link stage: the steps and the untracked-film hint only |

**Exact configuration.** Each arrangement is a row of `EXPLORED` in
`scripts/replay_arrangement.py`, at the commit that adds this doc, built with
`dataclasses.replace` from `TODAY`; every value not listed here is `TODAY`'s (batch 10, floor
0.7, threshold 0.5, limit 47, attach limit 25, cluster `max_tokens` 8192, dedup, release-change
and confirm windows 14 days, recency 4 days, reject rule as production ran it). Effort is unset
on every Claude call.

| | Pre-model steps | Link call | Gate | Cluster call |
|---|---|---|---|---|
| 1 | news classifier ≥ 0.05117; ranker top 3 | Haiku 5.5, production prompt | — | Opus 5.5, production prompt |
| 2 | news classifier ≥ 0.05117; ranker top 3 | DeepSeek V4-Flash (DeepInfra), identity prompt | — | Opus 5.5, cluster-news prompt |
| 3 | news classifier ≥ 0.05117; ranker top 3 | DeepSeek V4-Flash (DeepInfra), identity prompt | — | Sonnet 5.5, cluster-news prompt |
| 4 | ranker top 3 | DeepSeek V4-Flash (DeepInfra), identity prompt | Haiku 5.5, gate prompt | Opus 5.5, production prompt |
| 5 | news classifier ≥ 0.05117; ranker top 3; GLiNER spans for the hint | DeepSeek V4-Flash (DeepInfra), production prompt + untracked hint | — | Opus 5.5, production prompt |

**Models and thresholds.** The news classifier is `spike-data/ml/news.joblib` (TF-IDF word
n-grams, logistic regression), cut-off 0.05117 (`NEWS_CUTOFF`); the ranker
`spike-data/ml/rank.joblib`, k = 3 (`RANKER_K`); the hint's spans are GLiNER
`urchade/gliner_medium-v2.1` as shipped, threshold 0.5. The saved models are local, not
committed; NEU-3038 names them by checksum (§ *What NEU-3038 needs*).

**Prompts**, by file, at the commit named, with the SHA-256 of each prefix's text (first 16
hex digits) so a later edit shows:

| Prompt | Where | SHA-256 |
|---|---|---|
| Production link | `src/upmovies/link/linker.py` `_RETRIEVAL_INSTRUCTIONS`, last changed in `5684c39` | `15440b7f89dbcc7a` |
| Production cluster | `src/upmovies/link/cluster.py` `_INSTRUCTIONS`, last changed in `5684c39` | `db12fabb6c9f7c35` |
| Identity link | `scripts/replay_arrangement.py` `IDENTITY_LINK_INSTRUCTIONS` | `0e61878b2b44d675` |
| Gate | `scripts/replay_arrangement.py` `GATE_INSTRUCTIONS` | `11dccd8f1e60c3fd` |
| Cluster-news | `scripts/replay_arrangement.py` `CLUSTER_NEWS_INSTRUCTIONS` | `6422b1ea9afed28d` |
| Untracked hint | `scripts/replay_arrangement.py` `UNTRACKED_HINT` | `d050b86b4af50fc1` |

The script's prompts are built from production's text at import: the identity prompt replaces
only the "about" definition and drops "not-news"; the gate prompt is production's news rules;
cluster-news is production's cluster prompt plus a news-value paragraph.

## Spend (D-3031.14)

| Item | Spend |
|---|---|
| NEU-3036's replays | $1.85 |
| Fixture labeller checks, three runs | $11.33 |
| Training-week labels | $15.45 |
| True events | $0.21 |
| Haiku title extraction, fixture and training | $0.07 |
| Exploration replays, every arrangement, cache-deduplicated (§ *Approximations*) | $15.09 |
| **Total** | **$44.00 of $120** |

Replay spend is summed from the reply caches (`replays/cache/`), which hold every call that
returned a parseable answer once, so the two runs that crashed writing their summary (a JSON
encoding fault fixed in this ticket) and were re-run are counted. A billed call whose reply
did not parse is not cached: the four Sonnet link batches above, $0.05, are added from their
`replies.jsonl`. The cluster cache does not record its model, so its Sonnet replies
(`identity>cluster-news-sonnet`, $0.98 as billed) are counted at Sonnet's price rather than at
Opus's. The crashed runs' own `replies.jsonl` were overwritten by their re-runs,
which made no unparseable call on the same stories and models; any they made is not counted.

## Approximations

- **Model labels.** Every figure on the training weeks is scored against Sonnet 5.5, which
  missed the 0.85 bar on the fixture. Claude arrangements may be favoured.
- **One exploration week.** Every arrangement with a model call is scored on 2026-11-30 to
  2026-12-07 only; the pre-model steps on all four weeks.
- **The reply cache assumes a story's link verdict does not depend on its batch.** A story's
  verdict is reused when the model, instructions, day, candidate set and hint match, though the
  other stories in its batch differ. Cluster replies are reused only for an identical request.
- **The fixture's candidate sets** come from a catalog without the films ingested after its
  2026-08-08 pin, but with their later metadata (titles, cast) for the films it has.
- **Out-of-fold scores in the replay.** The classifier and ranker scores the replay reads for
  the exploration week come from models that never saw that week. The models saved for the
  hold-out (`spike-data/ml/*.joblib`) are fitted on all of the training weeks and the fixture.

## What NEU-3038 needs that this ticket does not give

- **Hold-out rows.** `spike_export.py window` refuses the hold-out, and the classifier, ranker
  and tagger read exported rows. NEU-3038 needs an export path that allows the hold-out, then
  `python -m spike_ml apply` with the saved models.
- **Which models are frozen.** The saved news classifier and ranker, and the tagger NEU-3039
  settles on, each named by file and checksum before the hold-out is read.
- **Which shortlist.** This one, or NEU-3039's revision of it.
- **No reply cache on the hold-out.** A hold-out replay never reads or writes the reply cache
  (`replay_cache` in `scripts/replay_arrangement.py`): `today`'s three runs must each call the
  models, or their spread, which the adoption rule reads, collapses to nothing.
