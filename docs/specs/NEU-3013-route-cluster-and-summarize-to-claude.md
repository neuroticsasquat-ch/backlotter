# NEU-3013 — Route cluster and summarize to Claude in production

**Ticket:** NEU-3013 · **Story:** NEU-3010 · **Blocked by:** NEU-3012 (merged, PR #585) ·
**Related:** NEU-3031 (the link spike), NEU-3018 (tvbf's routing ticket, done) ·
**ADRs:** `../adr/0012-production-runs-on-deepinfra.md`, and `0034`, which this ticket writes

Written by `/personal:planit NEU-3013` on 2026-12-13. The ticket says what to build. This file
settles what it left open. Where this file and the ticket differ, this file governs.

## Problem

Production routing still follows ADR-0012: all four model stages on DeepInfra. NEU-3012
measured the current Claude models against the DeepInfra pairs on the labelled back data, and
two stages passed. Until the result is acted on, those stages stay on the model that scored no
better, and the benchmark is a number with no decision attached.

## Facts checked on 2026-12-13

- **Two stages passed, and the cost fits.**
  `docs/measurements/2026-12-12-neu-3012-claude-benchmark.md`: cluster passes on
  `claude-opus-5-5`, summarize passes on `claude-haiku-5-5`, and no link candidate passed. The
  chosen mix projects to $15.94 a month without caching ($9.49 with), against $139 of
  headroom. So the ticket's "no stage passed" branch does not apply.
- **Link failed on link F1, which the benchmark doc says measures the wrong thing.** Haiku 5.5
  scored link F1 0.579 to 0.597 against a bar of 0.812. On should-publish F1 it scored 0.80
  against the production pair's 0.70, with recall down from 0.83–0.86 to 0.72–0.75.
  Should-publish F1 was rescored after the run and was not in the pass rule. NEU-3031 is the
  ticket that settles it.
- **A compose fallback is a seed, not production's value.** Coolify reads `${NAME:-seed}` once,
  stores a UI entry, and that entry is what reaches the container from then on
  (`tests/unit/test_config.py`, `test_prod_compose_fallbacks_match_the_code_defaults`). Merging
  new seeds changes nothing in production. The switch is the edit in each resource's Coolify
  UI.
- **Two resources hold the variables.** The API (`m23utbof9z9l4jrm74k400io`) and the worker
  (`frohfcyncbl7f2frdvzw3jwb`) each have their own copy (`AGENTS.md` → *The worker resource*).
  Every scheduled job runs on the worker's copy.
- **The ticket's check exercises the API only.** A run started from `/admin/ingest` lives in
  the API process (`routers/ingest_admin.py`). It says nothing about the worker's variables.
- **A by-hand run can make no call for a switched stage.** Local copy, 45 days to 2026-12-11:
  all 46 daily link runs made cluster calls (mean 17.3), and 4 of 46 synthesize runs made no
  summarize call. A by-hand run a few hours after the daily job has less to do than those.
- **Production's `ANTHROPIC_API_KEY` has made no call since 2026-08-08.** Which account it
  belongs to is unknown. On 2026-12-12 the old account's key ran out of credit mid-benchmark.
- **Nothing tests the stage pairs in the compose files.** The drift test in
  `tests/unit/test_config.py` pins the retrieval settings only. A mistyped model id in a seed
  would pass CI.
- **The production image ships `scripts/`** (`Dockerfile`, `prod` stage), so a script can be
  run by `docker exec` in either container.
- **The call timeout is 60 s** (`llm/retry.py`). Opus 5.5's slowest cluster replay p95 was
  15.4 s, so no timeout change is needed.
- **`AGENTS.md` and `CLAUDE.md` have no per-stage routing lines.** The ticket asks to update
  them. What exists is `CLAUDE.md`'s ADR list (33 ADRs, ending at 0033) and the comments in
  `docker-compose.prod.yml` and `.env.example`. D-3013.6 lists the real edits.
- **`CONTEXT.md` needs no change.** *Provider* and *Gateway* are defined without naming which
  provider serves which stage.

## Decisions

**D-3013.1 — The routing.**

| Stage | Provider | Model | Effort | Changed |
|---|---|---|---|---|
| link | `deepinfra` | `deepseek-ai/DeepSeek-V4-Flash` | — | no |
| cluster | `anthropic` | `claude-opus-5-5` | unset | **yes** |
| summarize | `anthropic` | `claude-haiku-5-5` | unset | **yes** |
| resolve | `deepinfra` | `deepseek-ai/DeepSeek-V4-Pro` | — | no |

Effort stays unset on every stage. That is what the benchmark ran (D-3012.8) and what the
thinking headroom was measured at (D-3011.5). `LINK_BATCH_SIZE` stays 10.

**D-3013.2 — Link stays on DeepInfra, and the ADR says why.** It failed the rule fixed before
the run. The score that favours Haiku 5.5 was computed afterwards, approximately, and trades
recall for precision on the stage ADR-0009 calls the lossy one. NEU-3031 tests that trade on an
end-to-end target. ADR-0034 records link as *not switched, pending NEU-3031*, not as a stage
Claude lost. Tom chose this on 2026-12-13.

Rejected: moving link to Haiku 5.5 now on should-publish F1, which overrides a pre-registered
rule with a number chosen after seeing the result. Also rejected: holding cluster and
summarize until NEU-3031 reports. Their verdicts do not depend on it.

Resolve was not benchmarked (no labelled set, payloads not stored). It stays, and the ADR says
so.

**D-3013.3 — Production gets a key from a workspace only backlotter uses, with a $40 monthly
spend limit.** Tom creates the workspace in the Anthropic Console on the Ultra account, sets
the limit, and creates the key. The same key goes on the API and the worker.

- The Console then shows backlotter's spend on its own.
- $40 is about 2.5 times the no-caching projection. Past it, the cluster call fails, the link
  stage fails, the daily job fails and its deadman fires. A wrong projection therefore shows
  itself, and no validation ticket is needed to compare it with a month of real spend.
- The key that is in Coolify today is replaced whatever account it belongs to.

Rejected: a key in the default workspace, where backlotter's spend is mixed with
sundayspin.fm's and the dev benchmark runs. Also rejected: keeping the current value and
letting the first call say whether it works.

**D-3013.4 — `scripts/check_stage_routing.py` proves a container's routing with one real call
per stage.** No arguments.

- It reads `get_settings()` and runs `validate_stage_configuration`.
- For each of the four stages it prints the provider, model and effort the settings resolve
  to, then makes one call through `Gateway(settings).for_stage(stage)` with that stage's model
  and a fixed trivial prompt ("Reply with the word ok.", a small `max_tokens`).
- One line per stage: stage, provider, model, effort, `ok`, latency, tokens, cost. A call
  that raises is printed with its error type, and the remaining stages still run.
- It exits 0 only when all four calls are `ok`.
- It opens no database session and writes no `ingest.llm_call` row. It never prints a key.

All four stages are called, not just the two that changed. The same command then proves the
DeepInfra key still works, and proves a rollback. A run costs under a cent.

Rejected: pressing *Run* on `backlotter-daily/scheduled`, which re-runs the whole chain
off-schedule to prove two variables. Also rejected: the environment hash diff alone, which
proves the worker's values equal the API's and never makes a call from the worker.
`scripts/probe_claude_models.py` does not fit: it needs the labelled fixture and the catalog,
makes 120 calls and costs about $4.

**D-3013.5 — One test proves the compose seeds would boot.** In `tests/unit/test_config.py`,
beside the drift test and under the same `skipif`: build `Settings` from the eight stage
fallbacks and the four `*_EFFORT` fallbacks read out of `docker-compose.prod.yml`, with dummy
keys, and call `validate_stage_configuration`. It fails on an unpriced pair, a model the
Anthropic adapter has no entry for, or an effort the model does not accept. It pins no
particular pair, so a later routing change needs no test edit.
`tests/unit/test_worker_compose.py` already holds the worker's file equal to the API's.

**D-3013.6 — The repository edits.**

- `docs/adr/0034-cluster-and-summarize-run-on-claude.md`, new (D-3013.7).
- `docs/adr/0012-production-runs-on-deepinfra.md`: the status line gains "superseded in part
  by ADR-0034 (2026-12-13): cluster and summarize run on Anthropic". Nothing else in it
  changes.
- `docker-compose.prod.yml` and `docker-compose.worker.yml`: the four fallbacks of D-3013.1.
- `docker-compose.prod.yml` comments:
  - the `ANTHROPIC_API_KEY` comment ("no stage routes here today") is replaced: both keys are
    now required;
  - "All four stages run on DeepInfra (ADR-0012)" becomes the D-3013.1 split, citing ADR-0034;
  - the "`cluster` is the one stage on the Pro tier" paragraph is rewritten for Opus 5.5,
    keeping the reason (the highest bar, and a quiet failure mode);
  - the `resolve` comment drops "so the whole deployment stays on one provider and one
    credential";
  - the `LINK_BATCH_SIZE` comment is left alone. Link has not moved.
- `.env.example`: the DeepInfra paragraph and the eight commented examples say what production
  runs now, and that production needs both keys.
- `CLAUDE.md`: the ADR list becomes 34 ADRs and names 0034.
- `AGENTS.md` → *The scheduled jobs*: one paragraph, **Stage routing**. It gives the D-3013.1
  table, says the values live in both resources' Coolify UIs, names
  `python scripts/check_stage_routing.py` as the proof after any change, and gives the
  rollback (D-3013.8).
- `scripts/check_stage_routing.py` and its unit test.

The code defaults stay Anthropic's older models (`claude-haiku-4-5`, `claude-sonnet-4-6`).
They are what a test or a script with no environment gets, and they are out of scope.

**D-3013.7 — What ADR-0034 records.**

- **Status:** accepted, NEU-3013. Supersedes ADR-0012 for cluster and summarize.
- **Context:** NEU-3012's measurement, the pass rule (D-3012.7), and the allowance.
- **Decision:** the D-3013.1 table, with each verdict's numbers cited from the doc, and effort
  unset.
- **Link and resolve:** D-3013.2.
- **Two providers again.** ADR-0012 chose one provider for one credential and one balance to
  watch. This reverses that for two stages. Why it is acceptable: a stage with no credential
  fails at boot, a failed call fails its stage, the daily deadman fires, and the workspace
  limit caps the spend (D-3013.3).
- **Consequences:** the projected cost; summarize's latency (p50 about 1.5 s against 0.3 s,
  which matters to nobody on a nightly job); Anthropic's explicit caching now engages on both
  prefixes (3,636 and 1,412 tokens); rollback (D-3013.8).
- **What the benchmark does not cover,** from the doc's last section: over-merging beyond the
  95 replayed decisions, summarize beyond four cases, any effort but the default.
- **Considered alternatives:** link on Haiku 5.5 now; holding everything for NEU-3031; an
  env-only flip that leaves the seeds on DeepInfra (the ticket's rejection); cluster on Sonnet
  5.5, which failed `parse_ok` by one reply.

**D-3013.8 — Rollback is env-only.** Set `CLUSTER_PROVIDER`, `CLUSTER_MODEL`,
`SUMMARY_PROVIDER` and `SUMMARY_MODEL` back to the DeepInfra pairs in both UIs and redeploy
both. `DEEPINFRA_API_KEY` stays set. `python scripts/check_stage_routing.py` proves it.

**D-3013.9 — The API is switched and proved before the worker.** The API runs no scheduled
job, so a bad key or a mistyped value there can hurt nothing: the script fails and the four
variables go back. Only then is the worker given the same values. The worker's deploy gate
refuses a deploy while a job is running, so the switch cannot land mid-run.

## Tests

- `tests/unit/scripts/test_check_stage_routing.py`, with a fake gateway: four `ok` calls print
  four lines and exit 0; one failing call exits non-zero and the other three still run; no
  line contains a key.
- The seed test of D-3013.5.
- While iterating, run `task test -- tests/unit/scripts/test_check_stage_routing.py
  tests/unit/test_config.py tests/unit/test_worker_compose.py`. The pre-commit hook runs the
  full suite once at the commit.

## Manual steps

After the PR is merged and both resources have deployed it (the script ships in the image).
`/finishit` walks these one at a time. Nothing waits on a schedule.

1. **Console.** On the Ultra account, create a workspace for backlotter, set its monthly spend
   limit to $40, and create a key in it.
2. **API, Coolify.** On `m23utbof9z9l4jrm74k400io` set `ANTHROPIC_API_KEY` (type Secret) to
   the new key, `CLUSTER_PROVIDER=anthropic`, `CLUSTER_MODEL=claude-opus-5-5`,
   `SUMMARY_PROVIDER=anthropic`, `SUMMARY_MODEL=claude-haiku-5-5`. Confirm the four `*_EFFORT`
   entries are empty. Leave `LINK_*` and `RESOLVE_*` alone. Redeploy.
3. **API, proof.** `docker exec <api container> python scripts/check_stage_routing.py` exits 0
   and prints the four pairs of D-3013.1. If it fails, put the four variables back and stop.
4. **Worker, Coolify.** The same five values on `frohfcyncbl7f2frdvzw3jwb`. Redeploy. If the
   deploy gate refuses because a job is running, redeploy once that job has ended.
5. **Worker, proof.** The same command in the worker container: exit 0, the same four pairs.
6. **Equal environments.** Run the hash command from `AGENTS.md` → *The worker resource* in
   both containers and diff. Only the differences listed there may appear.
7. **Real payloads.** Check in the Prefect UI that no `backlotter-daily` run is running. Then
   `POST /admin/ingest/link`, poll `GET /admin/ingest/{run_id}` until it is `succeeded`, then
   the same for `POST /admin/ingest/synthesize`.
8. **The rows.** Run this in production for the two run ids, through the API container's own
   session:

   ```sql
   select r.kind, c.stage, c.provider, c.model, count(*) as calls,
          count(*) filter (where not c.ok) as failed,
          count(*) filter (where c.parse_ok is false) as unparsed,
          count(*) filter (where c.truncated) as truncated,
          sum(c.cost_usd) as cost
   from ingest.ingest_run r
   join ingest.llm_call c on c.run_id = r.id
   where r.id in (:link_run, :synthesize_run)
   group by 1, 2, 3, 4
   order by 1, 2;
   ```

   Every row's pair is the one D-3013.1 gives for its stage, and `failed`, `unparsed` and
   `truncated` are 0. A stage with no row made no call in that run. Step 3 already proved it.

## Acceptance criteria

Each is checked in one sitting once the change is deployed and the manual steps are done.

1. `docs/adr/0034-cluster-and-summarize-run-on-claude.md` exists, names each stage's pair,
   cites the measurement doc and covers D-3013.7. ADR-0012's status line points at it.
   *Verified by:* reading both.
2. Both compose files and `.env.example` name `anthropic` / `claude-opus-5-5` for cluster and
   `anthropic` / `claude-haiku-5-5` for summarize, with link and resolve unchanged. *Verified
   by:* `git diff main -- docker-compose.prod.yml docker-compose.worker.yml .env.example`, and
   the seed test in CI.
3. `task test`, `task lint` and `task typecheck` pass. *Verified by:* the pre-commit hook, and
   CI for the two compose tests, which skip in the dev container.
4. Production's key is from a workspace only backlotter uses, with a $40 monthly limit.
   *Verified by:* the Console's workspace page, and the workspace's usage showing the calls of
   steps 3 and 5.
5. `python scripts/check_stage_routing.py` exits 0 in the API container and in the worker
   container, and each prints the four pairs of D-3013.1 with effort unset. *Verified by:*
   manual steps 3 and 5.
6. The two containers' environments differ only where `AGENTS.md` allows. *Verified by:*
   manual step 6.
7. A `link` run and a `synthesize` run started from `/admin/ingest` finish `succeeded`, and
   their `ingest.llm_call` rows show D-3013.1's pair for every stage that made a call, with
   none failed, unparsed or truncated. *Verified by:* manual steps 7 and 8.

Criterion 7 was weighed against waiting for the next scheduled daily run. The by-hand runs
answer now. The stage they may not reach is covered by criterion 5, which calls every stage in
the container the scheduled jobs run in.

## Out of scope

- **Link and resolve.** D-3013.2. Link's routing is NEU-3031's, or a follow-up's once the
  spike reports.
- **A watch after the switch.** Decided against on the Story. The deadman and `parse_ok` flag
  a bad run, and the workspace limit flags a cost overrun.
- **No validation ticket.** Every criterion is checked in one sitting, and no ticket carries a
  `**Validates:** NEU-3013` line.
- Removing the DeepInfra credential, the code defaults, `LINK_BATCH_SIZE`, an effort other
  than the default, and prompt changes to suit Claude.
- `CONTEXT.md`. No term changes.

## References

`docs/measurements/2026-12-12-neu-3012-claude-benchmark.md`;
`docs/specs/NEU-3012-claude-benchmark-on-back-data.md`;
`docs/specs/NEU-3011-anthropic-adapter-current-claude-models.md`;
`docs/adr/0012-production-runs-on-deepinfra.md`; `AGENTS.md` → *The worker resource*, *The
scheduled jobs*.
