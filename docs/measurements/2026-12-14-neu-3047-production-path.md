# The production path, proven equal to the hold-out's — 2026-12-14

> NEU-3047, spec `docs/specs/NEU-3047-ship-identity-cluster-news.md` D-3047.13, ADR-0035.
> Builds on `2026-12-14-neu-3038-end-to-end.md`, whose hold-out, rulings and adoption this
> re-reads on the shipped code. Not a second reading: no arrangement is chosen here, and nothing
> was tuned. It decides only whether the code ships.
>
> - **Date:** 2026-12-14, on Tom's Mac, in the dev containers, against the same local copy of
>   production NEU-3038 replayed.
> - **Code:** `main` at `c731a5a` (PR #596). The inference service was `task ml:serve`: the
>   `ml/` dev image on CPU, serving the three frozen models staged under `spike-data/models/`
>   and verified against `ml/models.toml`.
> - **Data:** `2026-12-14-neu-3047-runs/` holds the replay's `summary.json` and gzipped
>   `events.jsonl`, `today`'s three NEU-3038 runs copied unchanged (the scorer needs them for the
>   spread), the rulings it was scored against and `result.json`. The pre-model-only pass and
>   the raw replay output stay under the gitignored `replays/3047/`.

## Outcome

- **The code ships.** All three checks pass their bars, set before any of them ran.
- **The one replay scored event F1 0.748 at recall 0.722** (bars 0.720 and 0.720): 67 events
  published, 52 right, of 72 true. It sits inside the hold-out's three runs of the same
  arrangement (F1 0.735 to 0.761). Recall clears its bar by 0.002.
- **The CPU tagger changed nothing.** No story's classifier rejection and no kept story's top
  two films differ from the hold-out's frozen files.
- **It cost $2.71** ($0.05 link on DeepSeek V4-Flash, $2.66 cluster on Opus 5.5), under the
  ticket's $10 cap.

## The three checks

| Check | What runs | Bar | Result |
|---|---|---|---|
| Exact parity | `python -m ml_serve parity`: the function `/score` calls, with the frozen spans as input | every news score within 1e-6, every ranked order equal | 1,791 scored, 927 rejected; 0 score and 0 order differences |
| The CPU tagger | `replay_arrangement.py --service … --pre-model-only`: the service through the app's row builder and client, no model call | 0 rejection differences; at most 8 top-2 differences of 864 | 0 and 0 of 864; the service used 516 CPU-seconds |
| The one replay | `replay_arrangement.py --service … --no-cache`, production's link and cluster functions | event F1 ≥ 0.720 and recall ≥ 0.720 | F1 0.748, recall 0.722 |

| Run | Published | Right | Precision | Recall | Event F1 | Spent |
|---|---|---|---|---|---|---|
| `identity>cluster-news`, the service | 67 | 52 | 0.776 | 0.722 | **0.748** | $2.71 |
| `today`-1 (NEU-3038) | 119 | 53 | 0.445 | 0.736 | 0.555 | $3.28 |
| `today`-2 (NEU-3038) | 130 | 55 | 0.423 | 0.764 | 0.545 | $3.33 |
| `today`-3 (NEU-3038) | 128 | 54 | 0.422 | 0.750 | 0.540 | $2.94 |

## One new ruling

The replay published one story no NEU-3038 run had published, so it had no ruling and the
scorer refused to score (as it must: an unruled story never counts silently). Tom ruled it on
2026-12-14 before the score was read:

- Deadline, 2026-12-08, the Black List 2026 headed by the unproduced screenplay *71 Minutes To
  Sunrise*, linked to the catalog's *71 Minutes* (TMDB 1656778): the right film, **not
  production news, should not publish**. It counts as a wrong event here.

The frozen fixture (`tests/fixtures/link/holdout_rulings.json`) is left as NEU-3038 froze it, so
that reading still reproduces. `2026-12-14-neu-3047-runs/holdout_rulings.json` is that file with
this one story added (`pooled_by: ["neu-3047-replay"]`, never shown to Opus). The 72 true events
are unchanged, and `today`'s runs score exactly as in NEU-3038.

## Commands

```bash
task ml:stage -- --tagger spike-data/ft/gliner-news-archive --news spike-data/ml/news.joblib --ranker spike-data/rank/people.joblib
task ml:serve   # in its own terminal
docker compose exec upmovies-backend python scripts/replay_arrangement.py --arrangement 'identity>cluster-news' \
  --from 2026-12-07 --to 2026-12-14 --hold-out --service http://upmovies-ml-serve:8000 --pre-model-only \
  --out replays/3047/pre-model-only --news-scores spike-data/holdout/news.scores.jsonl --ranks spike-data/holdout/rank.people.jsonl
docker compose exec upmovies-backend python scripts/replay_arrangement.py --arrangement 'identity>cluster-news' \
  --from 2026-12-07 --to 2026-12-14 --hold-out --no-cache --service http://upmovies-ml-serve:8000 \
  --out replays/3047/replay --news-scores spike-data/holdout/news.scores.jsonl --ranks spike-data/holdout/rank.people.jsonl
docker compose exec upmovies-backend python scripts/spike_score.py hold-out \
  --rulings docs/measurements/2026-12-14-neu-3047-runs/holdout_rulings.json \
  --runs docs/measurements/2026-12-14-neu-3047-runs --out docs/measurements/2026-12-14-neu-3047-runs/result.json
```

Run again on the committed outputs, the last command writes a `result.json` with no diff from the
committed one.

## Approximations

The replay's own, the same for every arrangement (`2026-12-14-neu-3038-end-to-end.md` §
*Approximations*). One is new: the service's tagger ran on CPU, where the hold-out's ran on the
Mac's GPU. The pre-model-only pass is the evidence that it made no difference.
