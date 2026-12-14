# ADR-0035 — A classifier rejects first, the link call judges identity, the cluster call judges news

**Status:** Accepted 2026-12-14 (NEU-3047, spec
`../specs/NEU-3047-ship-identity-cluster-news.md`). Supersedes the link-side decision of
[ADR-0033](0033-a-rule-may-reject-a-story-only-the-model-links-one.md) when
`LINK_ARRANGEMENT=identity>cluster-news`; its reject side stands. Amends
[ADR-0034](0034-cluster-and-summarize-run-on-claude.md) in one respect: the link call's prompt
changes, and its routing does not. The evidence is the hold-out reading,
[`2026-12-14-neu-3038-end-to-end.md`](../measurements/2026-12-14-neu-3038-end-to-end.md).
**Built, not switched on:** the code default and both compose seeds are `today`. The one
replay (D-3047.13) and the host measurement (D-3047.14) both passed, below; the switch is an
environment change in both resources' UIs.

## Context

Production's link call decides two things at once: which film a story is about, and whether
it is news worth an event. On the hold-out (2026-12-07 to 2026-12-14, 1,791 stories, 72 true
events ruled by Tom) that arrangement, `today`, scored event F1 0.540 to 0.555 at precision
0.42 to 0.45: more than half of what it publishes is wrong.

NEU-3031 re-tested what ADR-0033 had closed, a non-model step deciding part of the link stage,
on an end-to-end event score. By the spike's adoption rule NEU-3038 picked
`identity>cluster-news`: its lowest run scored 0.735 at the same recall, and it projects $15.43
a month against $18.37. It existed only in a replay harness, with its three trained models on
one Mac.

## Decision

**Three deciders, in this order.** Under `identity>cluster-news`, for each link batch:

1. **Retrieval** rejects a story with no candidate, as today (ADR-0009).
2. **A news-value classifier** (TF-IDF and logistic regression, cut-off 0.05117) rejects a
   story it scores under the cut-off. This is a **classifier rejection**:
   `link_decided_by = 'classifier'`, `link_note = 'news-classifier'`, no model call. Every
   scored story keeps its `news_score`.
3. **The identity link call** (DeepSeek V4-Flash on DeepInfra, as ADR-0034 routes `link`) sees
   each kept story's top 2 films, chosen and ordered by a ranker over 26 features that reads a
   GLiNER tagger's spans and the candidates' seed-grade credits. Its prompt asks which film
   the story is about and nothing else. A link records `link_basis = 'identity'`.
4. **The cluster-news call** (Opus 5.5) judges news value as it groups: a film whose new
   stories include an identity link gets the cluster-news prompt (prompt version `4+news`),
   which may drop a group as `off_topic`. It reads the stories, not the setting, so switching
   either way is safe with stories linked and not yet clustered.

ADR-0033's rule keeps its own meaning. Its reject side may run in `shadow` beside this, and
reads the candidate set as retrieved; `on` with `identity>cluster-news` is refused at boot,
because that pair was never scored and its audit would compare a rule rejection with an
identity-only answer.

**One setting.** `LINK_ARRANGEMENT` is `today` or `identity>cluster-news`. It moves the
classifier, the ranker and the link prompt together, because the hold-out judged them as one
unit. Setting it back to `today` is the rollback.

**The models run in an inference service, not in the app.** `ml/` serves `POST /score` and
`GET /health` (Starlette) from its own image, as the `backlotter-ml` Coolify resource on the
`coolify` network, with no route and no token. The app sends JSON over HTTP and never imports
an ML library; `ml/` never imports `upmovies`. The feature code exists once, in `spike_ml`,
so what is served is what was trained. The service holds the cut-off and k, from the
manifest, so a threshold travels with its model file.

**The models are files on a host volume, pinned by a committed manifest.** `ml/models.toml`
names every file each model loads, with its SHA-256, and the model's parameters. The service
refuses to start when a file is missing or differs, so Coolify keeps the old container. The
files sit read-only under `/data/backlotter-ml/models/`, one directory per manifest entry, so
an old and a new model can sit side by side; the durable copy is a release on the private
repository `neuroticsasquat-ch/backlotter-models`, not on this public one, by Tom's decision of
2026-12-14 (the classifier's pickled vocabulary holds words from headlines). Replacing
a model is a file copy and a manifest change.

| Model | Manifest entry | SHA-256 |
|---|---|---|
| Tagger: GLiNER news, archive-trained, "film title" at 0.5 | `tagger` | `18d4fcc5bc6587766742604482df0bbe9f9213a518002c259a98d0ad36319f82` |
| News-value classifier, cut-off 0.05117 | `news` | `d8a28954a52a5884bcd12bb1dcedcf36b546b345581a28d155d8dfa26d5a92ce` |
| Ranker with the people features, k = 2 | `ranker` | `be61ce9f24917c3abc160ef4895526d0e1ae3e843ee43129aea3ad2807aad43c` |

**A service failure fails the batch.** The client gives a call 60 s and three attempts, 20 s
and 40 s apart, which covers a restart. After that the batch's stories stay `pending` and count
as failed, every later batch of the run fails without calling, and a run with nothing processed
finalizes `failed`. There is no fallback to `today`.

**Each run checks the classifier's share.** `ingest.run_classifier_health` records it per link
run, with the checksums `/health` reported. Outside 0.30 to 0.80 the run is noted; at 0.95 it
fails. Neither fires under 50 scored stories. The hold-out's share was 0.518 (0.43 to 0.76 by
day).

## Evidence that the code is the arrangement

- **Exact parity** (`python -m ml_serve parity`, the function `/score` calls, the frozen
  spans as input): 1,791 stories scored, 927 rejected, 0 news-score differences, 0 ranked-order
  differences.
- **The prompts** are the hold-out's, pinned by checksum in a unit test: identity link
  `0e61878b2b44d675`, cluster-news `6422b1ea9afed28d`.
- **The CPU tagger** changed nothing: 0 rejection and 0 top-2 differences of 864, through the
  service and the app's client.
- **The one replay** on the shipped code scored event F1 0.748 at recall 0.722 (bars 0.720 and
  0.720), for $2.71. Numbers:
  [`2026-12-14-neu-3047-production-path.md`](../measurements/2026-12-14-neu-3047-production-path.md).

## The host's figures

Measured on 2026-12-14 (D-3047.14) by `scripts/measure_ml_service.py` in the worker container
on `hetzner-01`, against the `backlotter-ml` resource: the last 7 days of production's stories
with a candidate set, in batches of 10, writing nothing. The bars, set before measuring: at
least 0.7 stories a second and peak memory at or under 3,500 MB. **Both are met.**

| Stories | Wall seconds | Stories a second | Service CPU seconds | Load seconds | Peak memory |
|---|---|---|---|---|---|
| 1,742 | 188.9 | 9.22 | 681.4 | 10.6 | 2,069 MB |

- A 400-story day takes about 45 s, and an hour's 15 stories under 2 s.
- The classifier rejected 895 of the 1,742 (0.514), against the hold-out's 0.518: inside
  classifier health's 0.30 to 0.80 band.
- Peak memory is the tagger's. It leaves about 1.9 GB of the 4 GB limit.

## Alternatives rejected

- **Everything in the app image**, the classifier and ranker as coefficients and the tagger
  through ONNX: the GLiNER port is unproven, the app image gains an ML runtime, and a retrain
  with a new feature becomes an app change.
- **Only the tagger as a service:** the feature code would exist twice.
- **A batch job before link:** the Prefect process worker cannot start another image, `ml/`
  would need the database, and a run from `/admin/ingest/link` would find unscored stories.
- **The models in the image, on Hugging Face, or in Git LFS:** a 781 MB pull on every build
  with a GitHub token in Coolify's; a new vendor; the LFS quota.
- **A shadow value of the setting, or a flag per step:** the hold-out is the evidence, and
  every other combination is an arrangement nobody scored.
- **Recording a classifier rejection as a rule verdict or a model verdict:** "rule verdict"
  would stop meaning the rule that can be read, and the link call's own rejection rate could no
  longer be read off the column.
- **The cluster stage reading the setting:** a rollback would then need a manual check that no
  identity link was waiting to cluster.

## The stricter reading

The adoption rule read each arrangement's recall from its lowest-F1 run, as the spec pinned it
before any score existed. Had it read each arrangement's lowest recall across its runs,
`identity>cluster-news` (0.708) would fail the recall floor by 0.042 and
`identity>cluster-news-sonnet` (0.736) would be the only qualifier. This ships the pinned
reading's pick. The Sonnet variant differs only in `CLUSTER_MODEL`, an environment value, so
choosing it later needs no code.

## Consequences

- The link stage has three deciders, and `link_decided_by` says which: `rule`, `classifier` or
  `model`. Rule health, `link_rule` and ADR-0033's figures keep meaning the frozen rule only.
- Production gains a third resource, deployed from `ml/**` and `docker-compose.ml.yml` only,
  and not gated on live runs.
- `ml/` is production code: CI's `ml` job runs its tests, and `task ml:test` locally.
- A model change is a manifest change in a PR plus a file copy on the host; a new feature is
  an `ml/` change and a retrain, not an app change.
