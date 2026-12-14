# NEU-3047 — Ship `identity>cluster-news`

**Ticket:** NEU-3047 · **Blocks:** NEU-3048 (validation) ·
**Related:** NEU-3031, NEU-3038, NEU-3039 (done); NEU-3040, NEU-3045, NEU-3046 (spikes that
measure on what this ships) ·
**Builds on:** `../measurements/2026-12-14-neu-3038-end-to-end.md`,
`../measurements/2026-12-14-neu-3039-taggers-and-people.md` § *What NEU-3038 needs*,
`NEU-3031-end-to-end-split-spike.md` ·
**ADRs:** `../adr/0033-a-rule-may-reject-a-story-only-the-model-links-one.md` (its link-side
decision is superseded here), `../adr/0034-cluster-and-summarize-run-on-claude.md`

Written by `/personal:planit NEU-3047` on 2026-12-14, from an interview with Tom. Where this
file and the ticket's description differ, this file governs.

## Problem

More than half of what production publishes is wrong. On the hold-out (2026-12-07 to
2026-12-14, 1,791 stories, 72 true events ruled by Tom) `today` scored event F1 0.540 to 0.555
at precision 0.42 to 0.45. `identity>cluster-news` scored 0.735 to 0.761 at the same recall and
projects $15.43 a month against $18.37. The adoption rule picked it (NEU-3038).

It exists only in a replay harness. Its three trained models are files on Tom's Mac, its two
prompts live in `scripts/replay_arrangement.py`, and its pre-model steps read JSONL files that
`ml/` wrote by hand. Nothing in production can run it.

## Facts checked on 2026-12-14

- **The arrangement** is the `identity>cluster-news` row of `EXPLORED` in
  `scripts/replay_arrangement.py`: `TODAY` with `candidate_set="ranker"`, `ranker_k=2`,
  `news_cutoff=0.05117` and `split="identity>cluster-news"`. Every other value is `TODAY`'s.
- **The three models** and their SHA-256 (NEU-3039's doc, checked again by NEU-3038):

  | Model | File under `spike-data/` | Size | SHA-256 |
  |---|---|---|---|
  | Tagger: GLiNER news, archive-trained, "film title" at 0.5 | `ft/gliner-news-archive/pytorch_model.bin` (with its directory) | 781 MB | `18d4fcc5bc6587766742604482df0bbe9f9213a518002c259a98d0ad36319f82` |
  | News-value classifier, cut-off 0.05117 | `ml/news.joblib` | 1.4 MB | `d8a28954a52a5884bcd12bb1dcedcf36b546b345581a28d155d8dfa26d5a92ce` |
  | Ranker with the people features, k = 2 | `rank/people.joblib` | 4 KB | `be61ce9f24917c3abc160ef4895526d0e1ae3e843ee43129aea3ad2807aad43c` |

- **The classifier and ranker are scikit-learn pipelines** saved with joblib (TF-IDF and
  logistic regression; logistic regression over 26 features). Their feature code is in
  `ml/src/spike_ml/learn.py` and `people.py` and nowhere else. The ranker reads the tagger's
  spans (`span_names_it` is its largest coefficient) and seed-grade credits.
- **The tagger is the heavy one.** In the `ml` container on CPU: 765 CPU-seconds and 78 s of
  wall time per 1,000 stories on 14 cores, 2,275 MB peak. On the hold-out it ran on the host's
  GPU, not CPU.
- **The classifier rejected 927 of the hold-out's 1,791 stories** (0.518), by replay day 0.43
  to 0.76 (computed from `spike-data/holdout/news.scores.jsonl`). About 125 stories a day
  reach the tagger and the ranker.
- **The production host has room.** `hetzner-01`: 8 cores, 64 GB, 51 GB available (Tom,
  `nproc; free -m`). Its 39 containers use about 13 GB between them and the largest holds
  4.4 GB (`docker stats`), so a 4 GB service is ordinary there. The host is shared with other
  projects' containers, most of them idle under 1% CPU.
- **Production's reject rule is in `shadow`.** Since 2026-12-11 every decided story carries a
  `link_rule` verdict and `link_decided_by = 'model'` (local copy). The hold-out replayed
  shadow as off, so the arrangement was measured with the rule changing nothing.
- **The cluster apply already drops an `off_topic` group** and rejects its stories with
  `link_note = off-topic` (`src/upmovies/link/cluster.py`, `apply_cluster_decisions`). The
  cluster-news prompt uses that, so it needs no new apply logic.
- **The stage set is closed and does not change.** The identity call is the `link` stage on
  DeepInfra and the cluster-news call is the `cluster` stage on Anthropic. No row of
  `ingest.llm_call` or `ingest.run_llm_usage` gains a stage.
- **The prompts' checksums** (first 16 hex of SHA-256, NEU-3037's doc § *Prompts*): identity
  link `0e61878b2b44d675`, cluster-news `6422b1ea9afed28d`, production link
  `15440b7f89dbcc7a`, production cluster `db12fabb6c9f7c35`.
- **`ml/` has no CI job and no production image.** Its Dockerfile holds dependencies only and
  its source is bind-mounted.
- **Link runs start in two places:** the worker's `daily` job and the API's
  `/admin/ingest/link`. Both need whatever the link stage needs.

## Vocabulary

Added to `CONTEXT.md` with this spec: **identity link**, **pre-model step**, **classifier
rejection**, **classifier health**. **Link verdict**, **should publish** and **model verdict**
are reworded so they hold under both arrangements.

Used in this file only:

- **The service**: the inference service built from `ml/` (D-3047.1).
- **The manifest**: the committed file that names each model file, its checksum and its
  parameters (D-3047.3).
- **Frozen files**: the hold-out's `news.scores.jsonl`, `window.tags-best.jsonl` and
  `rank.people.jsonl` under `spike-data/holdout/`.

## Decisions

**D-3047.1 — The trained pre-model steps run in an inference service built from `ml/`.** A
long-lived container that the link stage calls over HTTP. The app never imports an ML
library, `ml/` never imports `upmovies`, and the app image and `/opt/prefect-venv` gain
nothing (D-3031.15 stands, except that the two now exchange JSON over HTTP as well as JSONL
files). The feature code stays in one place, so what is served is what was trained.
- Rejected: everything in the app image (classifier and ranker exported to coefficients, the
  tagger through ONNX). The GLiNER port is unproven, the app image gains an ML runtime, and a
  retrain with a new feature becomes an app change.
- Rejected: a hybrid with only the tagger as a service. The feature code would exist twice.
- Rejected: a batch job before link. The Prefect process worker cannot start another image,
  `ml/` would need the database, and a link run from `/admin/ingest/link` would find unscored
  stories.

**D-3047.2 — One endpoint scores a link batch.**
- `POST /score` takes the run's day and a list of stories. Each story is a `spike_ml.contract`
  row (`id`, `title`, `dek`, `candidates` with `n`, `score` and the catalog fields) with the
  credit state of each candidate in `spike_export.py credits`'s shape.
- It answers, per story: `news_score`, `rejected`, `spans`, and `film_ids` with `scores`, the
  ranker's top k in order. The tagger and the ranker run only on stories the classifier keeps.
- **The service applies the cut-off and k.** They come from the manifest, so a threshold
  travels with its model file. The app obeys the answer and holds neither value.
- `GET /health` answers with each model's name and SHA-256, the model load time, and the
  process's current and peak memory. `/score` reports the CPU seconds it used.
- **One builder makes the rows.** A function under `src/upmovies/link/` builds a story's row
  and its candidates' credit states. The link stage and `scripts/spike_export.py` both call
  it, so an export and a production request cannot drift.
- **Only seed-grade credits are sent** (director, writers, top-5 billed cast), with companies
  and collection, as the ranker was fitted. Production sends them as they stand at the run. A
  replay sends them rewound to its day.

**D-3047.3 — Model files live on a host volume, and a committed manifest pins them.**
- `ml/models.toml` names, for each model, every file the service loads, each file's SHA-256,
  and the model's parameters: the classifier's cut-off, the ranker's k, the tagger's label and
  threshold. The three checksums in *Facts* must be the ones it carries.
- The files sit on a read-only volume on `hetzner-01`, in a directory named for the manifest
  entry, so an old and a new model can sit side by side.
- **The service refuses to start** when a file is missing or its checksum differs.
- The durable copy is a GitHub release on this repo holding the same files.
- **Replacing a model is a file copy and a manifest change.** No code changes unless the new
  model reads a new feature.
- Rejected: baking the files into the image (Coolify's build would need a GitHub token and
  pull 781 MB each time), a Hugging Face repo (a new vendor), Git LFS (the quota).

**D-3047.4 — The service is its own Coolify resource.**
- `backlotter-ml`, from a new `docker-compose.ml.yml`, on the `coolify` network. No ports, no
  Traefik labels, no public route and no token: it scores text and holds no data.
- `ml/Dockerfile` gains a `prod` target with the source copied in. Dependencies only the
  spike's offline commands need (Flair, spaCy and its model, the fine-tuning ones) move to a
  dependency group the `prod` target does not install. One lockfile.
- Memory limit 4 GB. A container healthcheck on `/health`.
- Its watch paths are `ml/**` and its compose file, so an app merge does not restart it.
- Its deploy is not gated on live runs. The app's client retries instead (D-3047.6).

**D-3047.5 — One setting switches the arrangement.** `LINK_ARRANGEMENT` is `today` (the
default in code and the compose seed) or `identity>cluster-news`. It moves the classifier, the
ranker and the link prompt together, because the hold-out judged them as one unit.
- `ML_SERVICE_URL` names the service. Both compose files pass both settings.
- A `validate_arrangement_configuration(settings)` runs where `validate_stage_configuration`
  does (the API's lifespan and `pipeline_run`). With `identity>cluster-news` it refuses an
  unset `ML_SERVICE_URL` and `LINK_RULE_REJECT_MODE=on` (D-3047.11). It makes no network
  call, so neither resource's deploy depends on the service being up.
- Rejected: a shadow value. The hold-out is the evidence, and D-3047.13 proves the path.
- Rejected: a flag per step. Every other combination is an arrangement nobody scored.

**D-3047.6 — A service failure fails the batch, loudly.** The client gives a call 60 s and
three attempts with backoff, which covers a restart. After that the batch fails as it does
when the link model is down: its stories stay `pending`, count as failed, and are retried by
the next run inside the recency window. A run with nothing processed finalizes `failed` and
the deadman fires. There is no fallback to `today` and no path that skips the pre-model steps.

**D-3047.7 — A batch runs in the harness's order.** With `identity>cluster-news`:
1. Batches are cut from the pending ids at `LINK_BATCH_SIZE` before anything is rejected, so
   a link call carries fewer than 10 stories, as it did on the hold-out.
2. Retrieve. Zero-candidate rejections commit, as today.
3. The service scores the rest. Classifier rejections are written and committed before the
   link call. Like rule rejections they are counted on the run row and kept out of
   `StageCounts.processed`, so a model outage still fails the run.
4. In `shadow`, the rule's verdict is stored on the stories about to reach the link call. It
   reads the candidate set as retrieved, not the ranker's cut.
5. The identity link call sees each story's top-k films in the ranker's order.
   `apply_retrieval_link_decisions` and the confidence floor are unchanged.

**D-3047.8 — A classifier rejection is a third decider.** The story is written `rejected`
with no film, `link_note = news-classifier` and `link_decided_by = 'classifier'`. A new
nullable `news.story.news_score` holds the score of every story the service scored, kept or
rejected. The migration widens `ck_story_link_decided_by`. Rule health, `link_rule` and
ADR-0033's figures keep meaning the frozen rule only.
- Rejected: recording it as a rule verdict, as the harness did. "Rule verdict" would stop
  meaning the rule that can be read.
- Rejected: recording it as a model verdict. The link call's own rejection rate could no
  longer be read off the column.

**D-3047.9 — A story records that it is an identity link, and the cluster stage reads that.**
- A new nullable `news.story.link_basis`, `identity` or `identity+news`, is written when the
  link call links a story. NULL on a rejection and on every story linked before this ticket,
  which reads as `identity+news`. No backfill.
- **The cluster call uses the cluster-news prompt when any of the film's new stories is an
  identity link.** It reads no setting. So `LINK_ARRANGEMENT` governs the link stage only, and
  switching either way is safe at any moment, including with stories linked and not yet
  clustered.
- A film whose new stories mix both kinds gets the cluster-news prompt. A story whose news
  value the link call already judged is then judged again, which can only drop it.
- The cluster-news prompt has its own prompt version, so the mention and organisation rows a
  call writes show which prompt produced them.
- Rejected: the cluster stage reading the setting, with a manual check before a rollback.
- Rejected: accepting the risk.

**D-3047.10 — The two prompts move into `src/upmovies/`, unchanged.**
`IDENTITY_LINK_INSTRUCTIONS` goes to `link/linker.py` and `CLUSTER_NEWS_INSTRUCTIONS` to
`link/cluster.py`. The harness imports them. A unit test pins the four checksums in *Facts*.
If a value in *Facts* differs from the text at the freeze commit `f93fc10`, the freeze commit
governs and the spec is corrected.

**D-3047.11 — The reject rule stays in `shadow`, and `on` is refused.** Shadow changes no
outcome under either arrangement. `LINK_RULE_REJECT_MODE=on` with `identity>cluster-news` is a
pair nobody scored, and its audit sample would compare a rule rejection with an identity-only
answer, so boot validation refuses it.
- **RV-10's shadow window ends at the switch,** as it was specced. From then on shadow
  compares the rule with an identity verdict, not a fused one. Re-planning the reject side's
  cutover is not this ticket.
- Rejected: forcing the rule off, which stops the shadow record.

**D-3047.12 — Each link run checks the classifier's rejection share.** A classifier rejection
is silent and final, and link is the lossy stage.
- A new `ingest.run_classifier_health` row per link run under `identity>cluster-news`:
  stories scored, classifier rejections, candidates retrieved and offered, the soft flag, and
  the model checksums `/health` reported at the run's start.
- **Soft tier:** a share under `LINK_CLASSIFIER_REJECT_WARN_LOW` (0.30) or over
  `LINK_CLASSIFIER_REJECT_WARN_HIGH` (0.80) flags the row and is named in the run's detail.
- **Hard tier:** a share at or over `LINK_CLASSIFIER_REJECT_MAX` (0.95) finalizes the run
  `failed`, as a retrieval-health hard breach does.
- Neither tier reads a run of fewer than `LINK_CLASSIFIER_HEALTH_MIN_STORIES` (50) scored
  stories. Both compose files pass all four.
- The hold-out's share was 0.518 over the window and 0.43 to 0.76 by day.
- **A hard breach is recoverable.** `AGENTS.md` gives the query that resets that run's
  classifier rejections to `pending`, so the next run judges them again.
- Rejected: recording the share with no band, and nothing at all.

**D-3047.13 — The new path is proven equal by exact parity, then one replay.** One noisy run
cannot show the code is the same: the hold-out's own three runs span 0.026.
1. **Exact parity, no model call.** A `spike_ml` command scores the hold-out's rows with the
   frozen spans given as input, through the function `/score` calls. Every story's news score
   must equal the frozen file's within 1e-6, and every story's ranked order must be the same.
   It exits non-zero on any difference. Only this command takes spans as input. The endpoint
   never does.
2. **The CPU tagger, counted.** `replay_arrangement.py` gains `--service <url>`: the news
   scores, spans and ranks come from the service through the app's builder and client, and
   the frozen files are read only as a reference. A `--pre-model-only` pass over the window
   makes no model call and reports how many stories' classifier rejection differs from the
   frozen files (must be 0) and how many kept stories' top-2 films differ (at most 8 of 864,
   about 1%). Over 8, stop and ask Tom before spending anything.
3. **One replay.** `identity>cluster-news --service … --hold-out --no-cache`, with the link
   and cluster calls made by production's functions, scored against
   `tests/fixtures/link/holdout_rulings.json`. It passes at **event F1 ≥ 0.720 and event
   recall ≥ 0.720**: the hold-out's lowest run less `today`'s spread, and the adoption rule's
   recall floor. About $2.70. This ticket's model spend is capped at $10.
- A run that fails the bar is not repeated and nothing is tuned. Stop and ask Tom.
- If the run publishes a story outside the ruled pool, Tom rules on it before scoring, as
  every published story was ruled on the hold-out.
- This is not a second reading: no arrangement changes whatever it scores. It decides only
  whether the code ships.
- Rejected: three replays judged by the lowest (about $8, and still no story-level proof).
  Rejected: parity alone, which never runs the production calls end to end.

**D-3047.14 — CPU time and memory are measured on the host before the switch.** With the
service deployed and `LINK_ARRANGEMENT=today`, a script in the worker container sends the
last 7 days of production's stories with a candidate set to `/score` in batches of 10 and
writes nothing. It reports stories, wall seconds, the service's CPU seconds, model load time
and peak memory.
- **Bars, set now:** at least 0.7 stories a second (a 400-story day in under 10 minutes), and
  peak memory at or under 3,500 MB. An hour's stories, about 15, then take well under a
  minute, which is what NEU-3040 would need.
- The figures go in the ADR. Under a bar, the setting is not switched and Tom decides.

**D-3047.15 — A new ADR records this, written in the implementation PR.** It supersedes
ADR-0033's link-side decision: the link call judges identity alone, a classifier rejects
before it, and the cluster call judges news value. It records the three deciders, the service,
the volume and the manifest, D-3047.14's measured figures, and the alternatives above. It
also records the stricter reading of the adoption rule, under which
`identity>cluster-news-sonnet` would be the pick. ADR-0033 gains a status line pointing to it,
ADR-0034 a note that the link stage's routing is unchanged and its prompt is not, and the
NEU-3031 spec a dated note on D-3031.15.

**D-3047.16 — `ml/` becomes production code.** A serving package sits beside `spike_ml` and
imports its tagging and feature code. Nothing is copied. `ci.yml` gains an `ml` job gated on
`ml/**`: ruff from the root config and `ml`'s pytest, with a stub tagger and small fitted
models built in the test, since the real files are not in the repo. The web framework is the
implementer's choice.

**D-3047.17 — The cluster model stays Opus 5.5.** `identity>cluster-news-sonnet` is not
shipped. `CLUSTER_MODEL` is an environment value, so choosing it later needs no code.

## What is built

| Where | What |
|---|---|
| `ml/` | The serving package (`/score`, `/health`), the manifest and its start-up check, the parity command, the `prod` image target, the dependency group split |
| `src/upmovies/link/` | The row builder, the service client, the identity link path in `_link_stage_retrieval`, classifier rejections, `link_basis`, the cluster prompt choice, classifier health |
| `src/upmovies/` | `LINK_ARRANGEMENT`, `ML_SERVICE_URL` and the four health settings; `validate_arrangement_configuration` |
| Schema | `news.story.news_score`, `news.story.link_basis`, the widened decider check, `ingest.run_classifier_health`. One migration; `upmovies/models.py` registers the new model |
| `scripts/` | `replay_arrangement.py --service` and `--pre-model-only`; `spike_export.py` on the shared builder; the host measurement script |
| Deploy | `docker-compose.ml.yml`; both app compose files and `test_worker_compose.py`; the `upmovies-ml` dev service able to serve; `task ml:*` |
| CI | The `ml` job |
| Docs | The ADR; `AGENTS.md` (the setting, the switch and its rollback, the service resource, replacing a model, the hard-breach reset); `CLAUDE.md`; the measurement doc |

Tests mock the service with respx. No app test starts it.

## The sequence

1. Build and merge with `LINK_ARRANGEMENT=today`. Nothing in production changes.
2. Locally: parity, the pre-model-only pass, the one replay (D-3047.13). Write the
   measurement doc.
3. Tom uploads the model files to the release and copies them to the host volume, and creates
   the `backlotter-ml` resource. The service starts only if every checksum matches.
4. On the host: the measurement (D-3047.14). Add the figures to the ADR.
5. Tom sets `LINK_ARRANGEMENT` and `ML_SERVICE_URL` in both Coolify UIs and redeploys both.
6. A hand-triggered link run, read by query (below).
7. NEU-3048 opens: seven nightly runs.

Steps 2 and 4 gate step 5. Rollback at any time is step 5 reversed.

## Acceptance criteria

Each is checked in one sitting. Nothing waits on a schedule. The ticket's last box waited for
the first nightly run; a hand-triggered run now replaces it. What needs days of live runs is
NEU-3048's.

| Criterion | How it is checked |
|---|---|
| A new ADR supersedes ADR-0033's link-side decision and records how the models are deployed, with the host's measured figures | Read the ADR; ADR-0033 and ADR-0034 carry their notes |
| The served models are the frozen ones | `/health` on the production service reports the three checksums in *Facts*; the manifest carries them |
| The service refuses a wrong file | An `ml` test starts it against a file whose checksum differs and it exits non-zero |
| The served scores equal the hold-out's | The parity command exits 0 on the hold-out rows and frozen files |
| The CPU tagger changes almost nothing | The pre-model-only pass reports 0 rejection differences and at most 8 top-2 differences |
| The production path scores as the hold-out did | The one replay's event F1 and recall are both at or over 0.720, in the measurement doc, reproduced by the scorer on its committed outputs |
| The prompts are the hold-out's | The unit test pinning the four checksums passes |
| The host carries it | The measurement reports at least 0.7 stories a second and peak memory at or under 3,500 MB |
| The setting switches back | An integration test links under each value. A story linked as an identity link while the setting is `today` at cluster time still gets the cluster-news prompt |
| `on` is refused | A unit test: `validate_arrangement_configuration` raises for `identity>cluster-news` with `LINK_RULE_REJECT_MODE=on`, and for an unset `ML_SERVICE_URL` |
| A service outage is loud | An integration test: with the service failing, the batch's stories stay `pending`, the run's failed count rises, and a run with nothing processed finalizes `failed` |
| The health band works | Unit tests for both tiers and the minimum; an integration test where a hard breach finalizes the run `failed` |
| The migration and the models agree | `tests/integration/test_migrations.py` passes |
| Production runs the arrangement | After the switch, `POST /admin/ingest/link`. Queries on that run show: stories with `link_decided_by = 'classifier'`; linked stories with `link_basis = 'identity'`; a `link` usage row on DeepSeek V4-Flash and a `cluster` row on Opus 5.5; at least one event with a story from the run; mention rows with the cluster-news prompt version; a classifier health row with the frozen checksums and no hard breach |
| The worker reaches the service | One command in the worker container gets `/health` |
| The suites pass | `task test`, `task lint`, `task typecheck`, `task ml:test`, and CI's `ml` job |

## Manual steps

- Upload the three models to a GitHub release and copy them to the host volume.
- Create the `backlotter-ml` Coolify resource with its volume and watch paths.
- Run the host measurement and read it against the bars.
- Set `LINK_ARRANGEMENT` and `ML_SERVICE_URL` in both Coolify UIs, redeploy both, and prove
  the two environments equal with the hash command in `AGENTS.md`.
- Trigger the link run and read the queries.
- Only if the replay publishes a story outside the ruled pool: rule on it.

## Out of scope

- **Seven nightly runs, the published-event rate, the week's Anthropic spend and the
  service's memory over time: NEU-3048** (validation ticket).
- A hand read of production's event precision. Tom declined it on 2026-12-14.
- NEU-3040 (hourly runs), NEU-3045 and NEU-3046 (cluster and classifier spikes). Their ship
  tickets come after this one.
- Any change to a threshold, a prompt or a model from the hold-out's configuration, and the
  people source.
- `identity>cluster-news-sonnet` (D-3047.17).
- Re-planning the reject side's cutover under the new arrangement (D-3047.11).
- Retraining, and any tooling to train or publish a model. A model swap is described, not
  automated.
- Removing the spike's offline commands from `ml/`.
- Caching the identity link prompt or changing any stage's routing.
