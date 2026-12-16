# The story-type filter judged on events lost — 2026-12-16

> NEU-3061, spec `docs/specs/NEU-3061-story-filter-events.md`, which builds on
> `docs/specs/NEU-3046-story-type-classifier.md` and its result,
> `2026-12-16-neu-3046-story-types.md`. The candidates were picked on the first three training
> weeks (stories fetched from 2026-11-09 up to 2026-11-30). The fourth, the replay week, was read
> once, after the freeze commit. Tom's rulings were read once, for one candidate. No replay ran.
>
> - **Date:** 2026-12-16, in the dev containers, plus the host's GPU for the winner's final fit
>   and its scores on the ruled stories.
> - **Data:** NEU-3046's 16 out-of-fold score files and the spike's exports under the gitignored
>   `spike-data/`, copied from the `sweep-task-failure-099066` worktree, not re-made. NEU-3046's
>   `measure` reproduces its own report from them byte for byte.
> - **These are model labels.** Events on the training weeks are Sonnet 5.5's groups
>   (`training.events.3039.jsonl`). The rulings are Tom's.

## Outcome

- **No.** The rulings check (D-3061.10) decided it. The winner, `after-link.tuned.news`, keeps
  **70 of the 72** ruled events, against a bar of 71. Today's classifier keeps all 72. Under
  D-3061.10 a fail ends the spike: no second candidate, no re-tuning, no replay.
- **The event rule changed the picture on the training weeks.** Four candidates passed the 10% bar
  on the picking weeks, against none under NEU-3046's story rule. The best,
  `after-link.tuned.news`, saved an estimated **15.1%**, and nothing else came within 2 points.
- **It held on the replay week.** It lost 2 of 69 events there, against today's 1: exactly the
  limit (D-3061.9). Its estimated saving there was 14.4%.
- **It failed on fresher stories.** On the ruled week it lost two single-story events, both
  scored at about 0.009 against a cut-off of 0.0128. The picking weeks' allowance of one extra
  event in 202 was spent twice on 72.
- **Spend: $0 of the $5 cap.** Nothing paid ran: the replay comes after the rulings check.
- **It came close and missed.** Under the spec, nothing follows from this ticket. Better models
  (Sonnet labels for the archive, batch-level filters, feed source as a feature) remain a later
  spike, if Tom wants one.

## The candidates (D-3061.1 to D-3061.8)

The picking weeks hold 5,232 stories: 290 should publish, in 202 true events. Today's classifier
loses 1 of those stories and 1 event, so each candidate may lose 2 events. The replay week's 1,794
stories were set aside. The cost population is the 507 picking-week stories that pass today's
classifier and have a labelled film: 289 should publish and 218 do not, in 292 batches. Today's
estimated cluster cost on `skip` is $5.08.

Columns:

- **Stories lost** counts should-publish stories, on the picking weeks (of 290) and on the fixture
  (of 283, reported and not limited, D-3061.3).
- **No-news** counts no-news stories rejected, of 218.
- **No-news only** is the saving with every should-publish story today's classifier keeps put back
  (D-3061.4).
- **Fitted** is the saving at `fit`'s costs on `skip` ($0.0071 a call, $0.0077 a should-publish
  story, $0.0029 another), reported and not judged (D-3061.7).

No candidate made an event late on the picking weeks except the two `embed.type` filters, one
event two days late each.

| Candidate | Cut-off | Events lost | Stories lost | Fixture stories lost | No-news | Added | Calls removed | Cost | Saving | No-news only | Fitted |
|---|---|---|---|---|---|---|---|---|---|---|---|
| today | 0.05117 | 1 | 1 | 0 | 0 | 0 | 0 | $5.08 | 0.0% | 0.0% | 0.0% |
| today-raised | 0.058658 | 2 | 2 | 0 | 4 | 0 | 3 | $5.03 | 0.9% | 0.8% | 0.8% |
| replace.words.news | 0.043808 | 2 | 2 | 4 | 17 | 17 | −3 | $5.09 | −0.2% | −0.8% | −0.2% |
| replace.words.type | 0.12175 | 2 | 4 | 6 | 84 | 12 | 16 | $4.66 | 8.2% | 7.3% | 7.1% |
| replace.embed.news | 0.08276 | 2 | 2 | 22 | 21 | 21 | −6 | $5.12 | −0.8% | −1.1% | −0.7% |
| replace.embed.type | 0.125926 | 2 | 5 | 24 | 79 | 15 | 5 | $4.77 | 6.0% | 5.3% | 5.1% |
| replace.tuned.news | 0.005057 | 2 | 2 | 14 | 102 | 8 | 27 | $4.51 | 11.2% ✓ | 10.6% | 9.6% |
| replace.tuned.type | 0.094195 | 2 | 2 | 16 | 31 | 19 | 1 | $5.02 | 1.2% | 0.7% | 1.1% |
| replace.average.news | 0.054372 | 2 | 2 | 12 | 49 | 12 | 6 | $4.88 | 3.8% | 3.2% | 3.3% |
| replace.average.type | 0.15015 | 2 | 2 | 14 | 100 | 10 | 18 | $4.60 | 9.4% | 9.3% | 8.0% |
| after-link.words.news | 0.066027 | 2 | 3 | 1 | 41 | 0 | 10 | $4.84 | 4.8% | 4.4% | 4.2% |
| after-link.words.type | 0.168151 | 2 | 5 | 7 | 87 | 0 | 20 | $4.57 | 9.9% | 9.2% | 8.6% |
| after-link.embed.news | 0.062539 | 2 | 2 | 10 | 27 | 0 | 7 | $4.92 | 3.2% | 3.0% | 2.8% |
| after-link.embed.type | 0.126402 | 2 | 3 | 8 | 69 | 0 | 14 | $4.70 | 7.4% | 7.0% | 6.4% |
| **after-link.tuned.news** | 0.012811 | 2 | 2 | 11 | **120** | 0 | 41 | $4.31 | **15.1%** ✓ | 14.8% | 13.1% |
| after-link.tuned.type | 0.181452 | 2 | 2 | 7 | 24 | 0 | 8 | $4.92 | 3.1% | 3.0% | 2.7% |
| after-link.average.news | 0.100827 | 2 | 2 | 10 | 110 | 0 | 30 | $4.43 | 12.7% ✓ | 12.4% | 11.0% |
| after-link.average.type | 0.233767 | 2 | 2 | 7 | 112 | 0 | 29 | $4.43 | 12.7% ✓ | 12.4% | 10.9% |

**Bar met: yes,** by four candidates (✓). **Winner: `after-link.tuned.news`** (D-3061.8). It saves
most, and no other passing candidate is within 2 points of it (the next is 12.7%).

Against NEU-3046: there, the story rule left an `after-link` filter one extra lost story, and the
best saving was 3.9%. Here every candidate uses its whole allowance of one extra event. Most lose
only that event's one or two stories, and the cut-offs rise far enough to reject up to 120 of the
218 no-news stories.

### The winner's lost events on the picking weeks

Two, against today's one. Neither is late. Each had one story:

- 2026-11-12, lost: 'Tangled' Takes Ciudad de la Luz From Up-and-Coming Studio to Production
  Must-Stop. Today's classifier loses this one too.
- 2026-11-12, lost: Glen Powell & Universal's New 2027 Comedy Is Officially Rated R.

## The freeze (D-3061.10)

The final fit took under 8 minutes on the host's GPU (MPS). It was `spike_ml final`, run through
the main checkout's host venv (`spike-data/types/run-final.sh`) rather than `task ml:run`, because
a `tuned` winner is fitted on the GPU (sequence step 6). It was trained on 18,498 stories. The
freeze commit is **`bde0394`**, with
`docs/measurements/2026-12-16-neu-3061-filter-settings.json`:

- cut-off 0.012811 after today's 0.05117;
- the replay-week allowance of 1 event;
- a rulings bar of 71 events kept;
- the saved model's SHA-256, `cfe62047faa4415e89effb72f0b104fbfa64f5696d177ffc22530dd85f920e74`.

## The replay week's labels (D-3061.9)

Read once, after the freeze commit, at the frozen cut-off, on the out-of-fold scores. The week has
1,794 stories: 115 should publish, in 69 events.

| | Events lost (of 69) | Stories lost (of 115) | Late events | No-news rejected (of 86) | Calls removed | Cost | Saving |
|---|---|---|---|---|---|---|---|
| today | 1 | 2 | 0 | 0 | 0 | $1.82 | 0.0% |
| after-link.tuned.news | **2** | 5 | 0 | 38 | 13 of 92 | $1.56 | 14.4% |

**Passes** (at most 2). The winner's two lost events:

- 2026-12-03, Berlinale's opening film, *Zoma*: all four stories lost. Today's classifier keeps
  three of them, so this is the extra event.
- 2026-12-06: Spider-Man: Beyond The Spider-Verse's Record-Breaking New Format Clarified By
  Producer, one story. Today's classifier loses this one too.

## The rulings check (D-3061.10)

Scored with `apply` from the final model on the 1,791 stories of `spike-data/holdout/window.jsonl`,
on the host's GPU. Read once:

| | Ruled events kept (of 72) | Should-publish stories kept (of 118) | No-news rejected (of 99 today passes) |
|---|---|---|---|
| today | 72 | 116 | 0 |
| after-link.tuned.news | **70** | 114 | 50 |

**Fails** (bar 71). The winner loses two ruled events. Each had one story that today's
classifier keeps, and the filter scores under its cut-off:

- 2026-12-10, Ruben Östlund on editing *The Entertainment System Is Down* for Cannes 2027
  (filter 0.0085, today 0.416).
- 2026-12-10, Connor Storrie's *Turpentine* going to Sundance (filter 0.0088, today 0.123).

Its other two lost stories, on *Scream 8* and the *Heated Rivalry* Christmas special, sit in
events that another story keeps. The filter would have rejected 50 of the 99 ruled no-news stories
today's classifier lets through, about the share the training weeks predicted.

## The replay (D-3061.11, D-3061.12)

Not run. The rulings check failed, so there was nothing to replay, and D-3061.12's ship rule does
not apply.

## Spend (D-3061.13)

| Use | Spend |
|---|---|
| Measures, the freeze and both checks | $0 (no model call) |
| Final fit and scoring | $0 (the host's GPU) |
| Replays | $0 (none ran) |
| **Total** | **$0 of $5** |

## Commands

From the worktree, with `spike-data/types/` and `spike-data/dupes/` copied from the
`sweep-task-failure-099066` worktree through the main checkout. The scripts run in the backend
container (`docker compose exec -T upmovies-backend …`). The fit and the scoring ran on the host
from the main checkout's ML venv, under `nohup`, with no other GPU job running.

```bash
# NEU-3046's table, reproduced from the copied files (identical to its measure.json)
python scripts/spike_filter.py measure --rows spike-data/training.jsonl \
    --fixture spike-data/fixture.jsonl --labels spike-data/training.labels.3039.jsonl \
    --news-scores spike-data/ml/news.scores.jsonl --scores-dir spike-data/types/scores \
    --types spike-data/types/training.types.jsonl \
    --production-costs spike-data/types/fit.control.json --out spike-data/types/measure.repro.json

# The candidates on events, the picking weeks only
python scripts/spike_filter.py measure --rows spike-data/training.jsonl \
    --fixture spike-data/fixture.jsonl --labels spike-data/training.labels.3039.jsonl \
    --news-scores spike-data/ml/news.scores.jsonl --scores-dir spike-data/types/scores \
    --events spike-data/training.events.3039.jsonl \
    --fitted-costs spike-data/types/fit.skip.json --out spike-data/types/measure.events.json

# The winner fitted on every fold, on the host's GPU
nohup sh spike-data/types/run-final.sh   # spike_ml final --filter after-link.tuned.news --device mps

# The freeze commit
python scripts/spike_filter.py freeze --measure spike-data/types/measure.events.json \
    --model-dir spike-data/types/final/after-link.tuned.news \
    --out docs/measurements/2026-12-16-neu-3061-filter-settings.json

# The replay week, once
git show bde0394:docs/measurements/2026-12-16-neu-3061-filter-settings.json | \
  docker compose exec -T upmovies-backend python scripts/spike_filter.py replay-week \
    --settings docs/measurements/2026-12-16-neu-3061-filter-settings.json --committed - \
    --rows spike-data/training.jsonl --labels spike-data/training.labels.3039.jsonl \
    --events spike-data/training.events.3039.jsonl --scores-dir spike-data/types/scores \
    --news-scores spike-data/ml/news.scores.jsonl

# The ruled stories scored on the host, then the rulings check, once
(cd ml && PYTHONPATH=src python -m spike_ml apply \
    --model ../spike-data/types/final/after-link.tuned.news/filter.joblib \
    --rows ../spike-data/holdout/window.jsonl --out ../spike-data/types/holdout.scores.jsonl \
    --device mps)
git show bde0394:docs/measurements/2026-12-16-neu-3061-filter-settings.json | \
  docker compose exec -T upmovies-backend python scripts/spike_filter.py rulings \
    --settings docs/measurements/2026-12-16-neu-3061-filter-settings.json --committed - \
    --model-dir spike-data/types/final/after-link.tuned.news \
    --scores spike-data/types/holdout.scores.jsonl \
    --news-scores spike-data/holdout/news.scores.jsonl \
    --rulings tests/fixtures/link/holdout_rulings.json
```

## Approximations

The spec's, all of which bear on the result:

- **The cut-off was read on the weeks it was judged on,** by 17 candidates, after a story sweep of
  the same weeks. The 15.1% flatters the winner, and it is the most tuned of the 17.
- **The limit is small.** Every candidate spent its whole allowance, so each cut-off sits exactly
  where one more event would be lost. One event moved the result, and the rulings found two.
- **The events are Sonnet's groups** on the training weeks and Tom's on the rulings.
- **A kept story is not a published event.** With no replay, nothing here says what the cluster
  call would have done with the stories the filter keeps.
- **The ruled stories were scored by the final model,** fitted on every fold and the archive. The
  replay week was read on the out-of-fold scores, as the spec fixes.

"Filter", "picking weeks", "replay week" and "true event" are this spike's terms, from the spec.
None is a `CONTEXT.md` term, and `CONTEXT.md` does not change: nothing ships.
