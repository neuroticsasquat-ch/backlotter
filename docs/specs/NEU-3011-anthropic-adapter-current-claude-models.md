# NEU-3011 — Let the Anthropic adapter run the current Claude models

**Ticket:** NEU-3011 · **Story:** NEU-3010 · **Blocks:** NEU-3012 (the benchmark) ·
**ADRs:** `../adr/0007-first-party-adapter-rather-than-litellm.md`,
`../adr/0012-production-runs-on-deepinfra.md`

Written by `/personal:planit NEU-3011` on 2026-12-12. The ticket says what to build. This file
settles what it left open and adds four facts it did not have. Where this file and the ticket's
Definition of done differ, this file governs.

## Problem

The gateway cannot route a stage to `claude-haiku-5-5`, `claude-sonnet-5-5` or
`claude-opus-5-5`. Boot validation refuses them because `_RATES` has no entry, and the adapter
sends a request shape they reject or cut short: a trailing assistant turn (a prefill), and a
`max_tokens` sized for a reply with no thinking.

## Facts checked on 2026-12-12

Against Anthropic's pricing page and model migration guide, and the SDK in `uv.lock`
(`anthropic` 2.19.0). The implementer re-reads the pricing page on the day and dates the
comment in `pricing.py`, as the existing entries do.

| Model | Input / output per MTok | Cache write | Cache read |
|---|---|---|---|
| `claude-haiku-5-5`, prompt up to 100,000 tokens | $0.10 / $0.50 | 1.25x | 0.10x |
| `claude-haiku-5-5`, prompt over 100,000 tokens | $0.50 / $2.50 | 1.25x | 0.10x |
| `claude-sonnet-5-5` | $2.00 / $10.00 | 1.25x | 0.05x |
| `claude-opus-5-5` | $4.00 / $20.00 | 1.25x | 0.05x |

- **Haiku 5.5 has two rate cards.** The card is chosen per request. A request's prompt length
  counts all of its input tokens, cache reads and cache writes included. The ticket did not
  know this.
- **A prefill is rejected by every model from 4.6 on**, `claude-sonnet-4-6` included. Of the
  models priced here, only `claude-haiku-4-5` accepts one.
- **`effort` is an error on `claude-haiku-4-5`.** `claude-sonnet-4-6` accepts `low`, `medium`,
  `high` and `max`. The three current models accept those and `xhigh`. With effort unset,
  Haiku 5.5 and Opus 5.5 run at `medium` and Sonnet 5.5 at `high`.
- **The three current models think by default**, and thinking counts against `max_tokens`.
  The SDK reports it apart from the reply, in `usage.output_tokens_details.thinking_tokens`.
- **They can refuse.** A refusal is an HTTP 200 with `stop_reason: "refusal"` and a category
  in `stop_details`.
- **Their tokenizer counts about 30% more tokens for the same text** than Haiku 4.5's and
  Sonnet 4.6's. The largest link prompt in the 30 days to 2026-12-11 was 40,919 DeepSeek tokens
  at `LINK_BATCH_SIZE=10` (local copy of `ingest.llm_call`).

The adapter already sends no `temperature`, `top_p` or `top_k`, which these models reject, and
already reads content blocks by type.

## Decisions

**D-3011.1 — The adapter keeps one table of what each Anthropic model accepts.** It lives in
`llm/anthropic.py`, the only module that knows Anthropic's wire format.

| Model | Prefill | Efforts | Thinking headroom |
|---|---|---|---|
| `claude-haiku-4-5` | yes | none | 0 |
| `claude-sonnet-4-6` | no | `low` `medium` `high` `max` | 0 |
| `claude-haiku-5-5` | no | all five | measured (D-3011.5) |
| `claude-sonnet-5-5` | no | all five | measured |
| `claude-opus-5-5` | no | all five | measured |

A model id with no entry raises, as `rates_for` does for an unpriced pair. A unit test pins
that every `("anthropic", model)` key in `_RATES` has an entry here.

Rejected: a flag on the pricing entry. Pricing is keyed on `(provider, model)` and shared by
every provider; these are facts about one vendor's request shape.

**D-3011.2 — Prefill is an allowlist.** Only a model whose entry says yes receives the
trailing assistant turn. For every other model the adapter does what `openai_compat._to_wire`
does: it drops the prefill when `prefill_required` is false and raises
`UnsupportedPromptError` when it is true. `claude-sonnet-4-6` therefore stops receiving one.
No stage sends it one today: `summarize` is the only stage with a prefill and its default
model is `claude-haiku-4-5`.

Rejected: listing the three new models as exceptions. The next model would 400 until someone
added it, and `claude-sonnet-4-6` would keep a prefill the API rejects.

**D-3011.3 — Effort is a per-stage setting that the gateway binds.**

- Four optional settings: `LINK_EFFORT`, `CLUSTER_EFFORT`, `SUMMARY_EFFORT`, `RESOLVE_EFFORT`,
  each `low | medium | high | xhigh | max`, default unset. An empty string is unset, because
  the compose files pass `"${LINK_EFFORT:-}"`.
- `stage_efforts(settings)` sits beside `stage_models` in `llm/gateway.py`.
- `Gateway.for_stage(stage)` returns a completer that carries that stage's effort. Clients stay
  pooled per provider. No pipeline, stage call site or the `Completer` protocol changes.
- `AnthropicClient.complete_call` takes an optional `effort`. Set, it is sent as
  `output_config={"effort": ...}`. Unset, the request has no `output_config`. The `thinking`
  parameter is never sent.
- A stage on DeepInfra or DeepSeek ignores its effort setting. This keeps the env-only
  rollback of ADR-0012 working with `*_EFFORT` left set.
- `validate_stage_configuration` reports a stage whose provider is `anthropic` and whose
  effort its model does not accept: any effort on `claude-haiku-4-5`, `xhigh` on
  `claude-sonnet-4-6`.
- Called directly with an effort its model does not accept, the adapter raises before sending.
  This covers a script that passes its own model, which boot validation never saw.
- `docker-compose.prod.yml` and `docker-compose.worker.yml` pass the four variables, empty by
  default. `.env.example` lists them, commented out.

NEU-3012 varies effort with `settings.model_copy(update={"link_effort": "low"})`, the way it
varies the provider with `overrides`.

Rejected: an `effort=` argument beside `model=` through both pipelines, which touches every
stage and every fake completer; and a field on `Prompt`, which names requirements, not one
vendor's setting.

**D-3011.4 — Thinking gets headroom, and the stage's ceiling still bounds the visible
reply.** For a model with a headroom above 0, the adapter sends
`max_tokens = prompt.max_tokens + headroom`. No stage's ceiling changes: link 2,048, cluster
`LINK_CLUSTER_MAX_TOKENS` (8,192), summarize 256, resolve 256.

`truncated` is true when either holds:

- `stop_reason` is `max_tokens`; or
- the model has headroom and the visible reply, `output_tokens` minus `thinking_tokens`, is
  longer than `prompt.max_tokens`.

In the second case the text is returned whole and the stage parses it as usual. The flag says
the reply ran past the stage's ceiling, as it would have without thinking. When the response
carries no `output_tokens_details`, only the first test applies.

Rejected: raising the stages' own ceilings, which also loosens them for DeepInfra and
`claude-haiku-4-5`.

**D-3011.5 — Each model's headroom is measured, not guessed.** `scripts/probe_claude_models.py`
(D-3011.9) makes 5 real calls per stage, model and effort, at effort unset and at `low`. A
model's headroom is twice the most thinking tokens seen in any of its 40 calls, rounded up to
the next power of two, and at least 1,024. The constant in the table carries a comment with
the date and the observed maximum.

Link is measured at a batch of 10 stories, production's `LINK_BATCH_SIZE`. A stage run at an
effort above the two measured, or link at a larger batch, needs the probe re-run first. The
`truncated` column shows when that was skipped.

**D-3011.6 — A refusal is a failed call.** When `stop_reason` is `refusal` the adapter records
the call with `ok=False`, `error_type="RefusalError"` and the tokens the response reports,
then raises `RefusalError` carrying the category. `RefusalError` is defined in `llm/types.py`
and exported from `upmovies.llm`. It is not retried. Each stage handles it as it handles any
failed call today, so on link, the lossy stage, one refused story fails its batch.

The adapter never sends `fallbacks`. Anthropic's server-side fallback answers from another
model, and the row would be priced and attributed to the model that refused. That is the
misattribution the gateway's never-falls-back rule exists to prevent.

Rejected: passing the empty text through to the stage's parser. The row would read
`parse_ok=False`, the same as a model that cannot hold the output format.

**D-3011.7 — `Rates` can carry a second rate card.**

- `Rates` gains a required field `long_prompt`, with no default, like the other four. It is
  `None` or a threshold and that card's `input_per_mtok` and `output_per_mtok`. The six
  existing entries say `None`. The cache multipliers apply to whichever card is chosen.
- `price()` chooses the card from the call's own prompt size:
  `input_tokens + cache_read_input_tokens + cache_creation_input_tokens`, over the threshold.
- New entries `HAIKU_5_5` (with the long-prompt card at 100,000), `SONNET_5_5` and `OPUS_5_5`,
  keyed under `anthropic` in `_RATES`. The 4.5 and 4.6 entries stay.
- `record_llm_usage` stops pricing the summed usage, because a per-request threshold cannot be
  applied to a sum. It stores the sum of that run and stage's `ingest.llm_call.cost_usd`, or 0
  when there are none. Its signature does not change, and it still calls `rates_for`, so an
  unpriced pair still raises there. Every caller already writes its call rows first
  (`link/pipeline.py`, `link/resolve/pipeline.py`, `synthesize/pipeline.py`).

For a flat entry the sum of per-call costs equals the price of the summed usage, so past rows
and `test_historical_rows_reprice_to_their_recorded_cost` are unaffected.

Rejected: pricing Haiku 5.5 at the lower card only. A call over the threshold would be stored
at a fifth of its cost, the silent mispricing ADR-0007 was decided on.

**D-3011.8 — Comments that name cache floors are corrected.** `_to_wire`'s docstring gives the
floors for Haiku 4.5 and Sonnet 4.6 only. It says instead that the floor is per model. The
`cache_control` marker stays unconditional.

**D-3011.9 — One committed script makes the real calls.** `scripts/probe_claude_models.py`,
run in the container, in the style of `scripts/verify_provider_capabilities.py`. Findings are
printed, not asserted, and the unit suite never touches the network.

Part 1, capability claims, one call each through the SDK directly, since the adapter would
strip what is being tested:

- a prefill sent to `claude-haiku-5-5`, `claude-sonnet-5-5`, `claude-opus-5-5` and
  `claude-sonnet-4-6` is answered with a 400, and `claude-haiku-4-5` accepts it;
- `effort` sent to `claude-haiku-4-5` is answered with a 400.

If a call contradicts the table in D-3011.1, the table follows the API and the PR says so.

Part 2, the stage matrix: 3 models x 4 stages x 2 efforts (unset, `low`) x 5 calls = 120
calls, each through `Gateway.for_stage`, so the bound effort and the headroom are what is
measured. Prompts are the stages' real ones:

| Stage | Prompt | Parser that grades the reply |
|---|---|---|
| link | `build_retrieval_link_request` on the first 10 stories of `tests/fixtures/link/validation_set.json`, candidates retrieved as `validate_linking.py` does | the link parse rule in `verify_provider_capabilities.py` (`_link_output_parses`) |
| cluster | `assemble_cluster_payload` for the film with the most stories in the same fixture, as `validate_clustering.py` builds it | `parse_cluster_groups` returns groups |
| summarize | `build_summary_request` on the first case in `tests/fixtures/synthesize/summary_cases.json` | `parse_summary` |
| resolve | `build_tiebreak_request` on a question and options written in the script | `parse_tiebreak_reply` |

Per cell it prints: calls that returned, errors by type, `truncated` count, parser verdict as
n/5, the most thinking tokens, the longest visible reply beside the stage's ceiling, p50
latency and cost by `price()`.

`--headroom N` overrides every model's headroom for a sizing run. The procedure:

1. Run with `--headroom 16384`. Read each model's most thinking tokens.
2. Set the three constants by D-3011.5.
3. Run with no override. This output goes on the PR.

Each full run costs about $4 at list prices, most of it the link prompt on Opus 5.5. Two runs
are about $8, against the Anthropic allowance.

## Tests

Unit, `tests/unit/llm/`:

- `test_pricing.py`: `rates_for("anthropic", m)` for the three models; a Haiku 5.5 call at
  100,000 prompt tokens prices on the lower card and at 100,001 on the higher, with cache
  reads and writes counted toward the threshold; `Rates` requires all five fields.
- `test_anthropic.py`: no trailing assistant turn to each of the three current models and to
  `claude-sonnet-4-6` when `prefill_required` is false; `UnsupportedPromptError` when true;
  `claude-haiku-4-5` still receives it. Effort present in the request body when set, absent
  when unset, and refused before sending for `claude-haiku-4-5`. `max_tokens` on the wire is
  the ceiling plus headroom for a current model and the bare ceiling for `claude-haiku-4-5`.
  A reply whose visible tokens exceed the ceiling is recorded `truncated`. A refusal records
  `ok=False` with `error_type="RefusalError"` and raises. An unknown model id raises. Every
  priced Anthropic model has a table entry.
- `test_gateway.py`: `for_stage` carries the stage's effort to the Anthropic request, and a
  stage overridden to DeepInfra sends none. `validate_stage_configuration` reports effort on
  `claude-haiku-4-5` and `xhigh` on `claude-sonnet-4-6`, and passes effort on a DeepInfra
  stage.
- `tests/unit/test_config.py`: an empty `LINK_EFFORT` is unset; an unknown value fails.

Integration:

- `tests/integration/test_startup.py`: the app boots with a stage routed to `anthropic` /
  `claude-haiku-5-5`, and with that stage's effort set to `low`.
- `run_llm_usage.cost_usd` equals the sum of the run's `llm_call.cost_usd` for the stage,
  shown with a Haiku 5.5 stage that makes one call over the threshold and one under. Put it
  beside the existing `record_llm_usage` tests.

## Documents

- `CONTEXT.md`: **Effort**, **Thinking headroom** and **Refusal** are added and **Truncated**
  is widened. Done with this spec.
- `CLAUDE.md`, the LLM gateway bullet: one sentence saying the gateway also binds a stage's
  effort.
- `.env.example`: the four `*_EFFORT` variables.

## Acceptance criteria

Each is checkable in one sitting. Nothing here waits on a schedule or a soak.

1. `rates_for("anthropic", m)` returns rates for each of the three models, and Haiku 5.5
   prices by prompt length. *Verified by:* `task test -- tests/unit/llm/test_pricing.py`.
2. The adapter's prefill, effort, headroom, truncation and refusal behaviour is as D-3011.1 to
   D-3011.6 say. *Verified by:* `task test -- tests/unit/llm`.
3. The app boots with a stage on `anthropic` / `claude-haiku-5-5`, and refuses an effort its
   model does not accept. *Verified by:* `tests/integration/test_startup.py` and
   `test_gateway.py`, in the pre-commit run.
4. A run's stage cost is the sum of its call rows. *Verified by:* the integration test above.
5. Part 1 of the probe confirms the capability table, or the table was corrected to match.
   *Verified by:* the output on the PR.
6. In the final probe run, all 120 calls return without an API error and with `truncated`
   false, and every cell has at least one reply its stage's parser accepts. The n/5 parser
   verdict per cell is on the PR. A cell below 5/5 is a quality finding for NEU-3012, not a
   blocker here. *Verified by:* the output on the PR.
7. `task test`, `task lint` and `task typecheck` pass. *Verified by:* the pre-commit hook.

## Manual steps

Before the PR is opened, by whoever implements, in the dev container with a real
`ANTHROPIC_API_KEY` in `.env`:

1. Run the probe's sizing run, set the headroom constants, run it again (D-3011.9).
2. Paste the final run's output on the PR.

Nothing after merge. No migration, and no production setting changes: the four `*_EFFORT`
variables are unset, and every stage stays on DeepInfra.

## Out of scope

- The code defaults (`claude-haiku-4-5`, `claude-sonnet-4-6`) and production routing. NEU-3013
  decides routing.
- Removing the 4.5 and 4.6 rates. Past rows still re-price against them.
- Any prompt wording change, including replacing summarize's prefill with structured output.
- How good the replies are, and what the stages would cost a month. That is NEU-3012.
- An effort setting for DeepInfra or DeepSeek.
- Efforts above `low` and the default, and link batches above 10. They are unmeasured, and
  D-3011.5 says to re-run the probe before using them.
- A column for the refusal category. `error_type` and the log line carry it.
- No validation ticket: every criterion above is checked in one sitting.
