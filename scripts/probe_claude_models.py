"""Measure what the current Claude models do with this repo's four stage prompts (NEU-3011).

Two parts, both against the live Anthropic API, so this is a measurement rather than a test:
findings are printed, never asserted, and the unit suite never touches the network
(`CLAUDE.md`). Run in the container, with `ANTHROPIC_API_KEY` in `.env` and the local catalog
loaded (the link prompt retrieves candidates from it, as `validate_linking.py` does):

    task shell
    python scripts/probe_claude_models.py --headroom 16384   # sizing run
    python scripts/probe_claude_models.py                    # the run that goes on the PR

**Part 1, capability claims.** One call each through the SDK directly, because the adapter
would strip what is being tested: does each model answer a prefill with a 400, and does
`claude-haiku-4-5` answer `effort` with one? If a call contradicts `llm.anthropic
._CAPABILITIES`, the table follows the API.

**Part 2, the stage matrix.** 3 models x 4 stages x 2 efforts (unset, `low`) x 5 calls, each
through `Gateway.for_stage`, so the effort the gateway binds and the thinking headroom the
adapter adds are what is measured (D-3011.9). Each reply is graded by its own stage's parser.

Sizing the headroom (D-3011.5): run with `--headroom 16384`, read each model's most thinking
tokens, set the constants in `_CAPABILITIES` to twice that rounded up to a power of two (at
least 1,024; the summary line computes it), then run again with no override.

A full run costs about $4 at list prices, most of it the link prompt on Opus 5.5.
"""

import argparse
import asyncio
import statistics
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

from anthropic import APIStatusError, AsyncAnthropic
from sqlalchemy import select

from upmovies.catalog.models import Film
from upmovies.config import Settings, get_settings
from upmovies.db import SessionLocal
from upmovies.link.cluster import assemble_cluster_payload, parse_cluster_groups
from upmovies.link.linker import (
    StoryCandidates,
    apply_retrieval_link_decisions,
    build_retrieval_link_request,
    story_dek,
)
from upmovies.link.resolve.candidates import Candidate
from upmovies.link.resolve.scoring import Mention
from upmovies.link.resolve.tiebreak import (
    TiebreakQuestion,
    build_tiebreak_request,
    parse_tiebreak_reply,
)
from upmovies.link.retrieval.index import build_candidate_index
from upmovies.link.retrieval.select import select_candidates
from upmovies.link.validation import ValidationItem, load_validation_set
from upmovies.llm import anthropic as anthropic_adapter
from upmovies.llm.gateway import STAGES, Gateway
from upmovies.llm.pricing import price, rates_for
from upmovies.llm.types import CallLog, CallResult, Effort, Prompt, Usage
from upmovies.news.models import Story
from upmovies.synthesize.summarizer import EventInput, build_summary_request, parse_summary
from upmovies.synthesize.summary_eval import load_summary_cases

MODELS = ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5")
EFFORTS: tuple[Effort | None, ...] = (None, "low")
CALLS_PER_CELL = 5
# Production's `LINK_BATCH_SIZE` (docker-compose.prod.yml). Headroom measured at this batch
# holds only for batches up to it.
LINK_BATCH = 10
# Concurrent calls. Enough to finish in minutes, few enough to stay clear of rate limits.
CONCURRENCY = 6

_LINK_FIXTURE = "tests/fixtures/link/validation_set.json"
_SUMMARY_FIXTURE = "tests/fixtures/synthesize/summary_cases.json"
_SUMMARY_MAX = 500  # `validate_clustering.py`'s per-story summary cut, mirrored

# Which setting carries each stage's effort, for `Settings.model_copy`.
_EFFORT_FIELD = {
    "link": "link_effort",
    "cluster": "cluster_effort",
    "summarize": "summary_effort",
    "resolve": "resolve_effort",
}


# --- part 1: capability claims ----------------------------------------------------------


async def _status(client: AsyncAnthropic, **kwargs) -> str:
    try:
        await client.messages.create(max_tokens=64, **kwargs)
    except APIStatusError as exc:
        return f"HTTP {exc.status_code}: {str(exc.message)[:140]}"
    return "HTTP 200"


async def probe_capabilities(api_key: str) -> None:
    print(f"\n{'=' * 78}\nPART 1 — capability claims, through the SDK directly\n{'=' * 78}")
    hi = [{"role": "user", "content": "Name one primary colour."}]
    prefilled = [*hi, {"role": "assistant", "content": "One primary colour is"}]
    async with AsyncAnthropic(api_key=api_key, max_retries=2) as client:
        for model in ("claude-haiku-4-5", "claude-sonnet-4-6", *MODELS):
            expected = "200" if anthropic_adapter.capabilities_for(model).prefill else "400"
            got = await _status(client, model=model, messages=prefilled)
            print(f"  prefill  -> {model:<18} table expects {expected}: {got}")
        for model, effort in (("claude-haiku-4-5", "low"), ("claude-sonnet-4-6", "xhigh")):
            accepts = effort in anthropic_adapter.capabilities_for(model).efforts
            got = await _status(client, model=model, messages=hi, output_config={"effort": effort})
            print(
                f"  effort={effort:<5} -> {model:<18} table expects "
                f"{'200' if accepts else '400'}: {got}"
            )


# --- part 2: the stage prompts ----------------------------------------------------------


@dataclass(frozen=True)
class StagePrompt:
    """A stage's real prompt and the stage's own verdict on a reply to it."""

    prompt: Prompt
    accepts: Callable[[str], bool]


class _LinkGrader:
    """`link`'s own rule: the decisions apply without raising. Fresh `Story` objects each time,
    with the prompt's ids, because applying the decisions mutates the stories it is handed."""

    def __init__(self, rows: list[tuple[ValidationItem, Story, StoryCandidates]], floor: float):
        self._rows = rows
        self._floor = floor

    def __call__(self, text: str) -> bool:
        batch = [
            StoryCandidates(story=_story(item, story.id), candidates=entry.candidates)
            for item, story, entry in self._rows
        ]
        try:
            apply_retrieval_link_decisions(raw=text, batch=batch, floor=self._floor)
        except Exception:
            return False
        return True


class _ClusterGrader:
    def __init__(self, n_stories: int):
        self._n = n_stories

    def __call__(self, text: str) -> bool:
        return parse_cluster_groups(text, n_stories=self._n) is not None


class _SummaryGrader:
    def __call__(self, text: str) -> bool:
        try:
            parse_summary(text)
        except Exception:
            return False
        return True


class _TiebreakGrader:
    def __init__(self, option_count: int):
        self._n = option_count

    def __call__(self, text: str) -> bool:
        return parse_tiebreak_reply(text, option_count=self._n).usable


def _story(item: ValidationItem, story_id: UUID) -> Story:
    return Story(
        id=story_id,
        source=item.source,
        url=item.url,
        title=item.title,
        raw={"summary": item.summary},
    )


async def build_stage_prompts(settings: Settings) -> dict[str, StagePrompt]:
    validation_set = load_validation_set(_LINK_FIXTURE)
    items = validation_set.items
    # The catalog and the prompts' `as_of_date` are read as of the day the fixture was
    # labeled, as `validate_linking.py` reads them.
    as_of = validation_set.as_of_date or datetime.now(UTC).date()
    async with SessionLocal() as s:
        index = await build_candidate_index(s, as_of=as_of)
        film_by_tmdb = {f.tmdb_id: f for f in (await s.execute(select(Film))).scalars().all()}

    # link: the first LINK_BATCH fixture stories retrieval offers a candidate for. A story with
    # none never reaches the model (it is rejected without a call), so it would not be in a
    # production batch either.
    rows: list[tuple[ValidationItem, Story, StoryCandidates]] = []
    for item in items:
        story = _story(item, uuid4())
        candidates = select_candidates(
            index,
            headline=story.title,
            dek=story_dek(story),
            threshold=settings.link_retrieval_threshold,
            limit=settings.link_retrieval_max_candidates,
        )
        if candidates.is_empty:
            continue
        rows.append((item, story, StoryCandidates(story=story, candidates=candidates)))
        if len(rows) == LINK_BATCH:
            break
    link = StagePrompt(
        build_retrieval_link_request([entry for _, _, entry in rows], as_of),
        _LinkGrader(rows, settings.link_confidence_floor),
    )

    # cluster: the film with the most clusterable stories in the same fixture, built as
    # `validate_clustering.py` builds it.
    by_film: dict[int, list[ValidationItem]] = {}
    for it in items:
        if (
            it.relation == "about"
            and it.is_production_news is not False
            and it.expected_film_tmdb_id is not None
            and it.expected_film_tmdb_id in film_by_tmdb
        ):
            by_film.setdefault(it.expected_film_tmdb_id, []).append(it)
    tmdb_id, film_items = max(by_film.items(), key=lambda kv: len(kv[1]))
    film = film_by_tmdb[tmdb_id]
    cluster = StagePrompt(
        assemble_cluster_payload(
            film_title=film.title,
            film_year=film.release_date.year if film.release_date else None,
            film_release_date=film.release_date,
            existing_payload=[],
            new_payload=[
                {"n": i, "title": it.title, "summary": (it.summary or "")[:_SUMMARY_MAX]}
                for i, it in enumerate(film_items, start=1)
            ],
            run_date=as_of,
            max_tokens=settings.link_cluster_max_tokens,
        ),
        _ClusterGrader(len(film_items)),
    )

    # summarize: the first real case, prefill and all — the adapter decides what to do with
    # the prefill, which is part of what is measured.
    case = load_summary_cases(_SUMMARY_FIXTURE)[0]
    summarize = StagePrompt(
        build_summary_request(
            EventInput(
                event_type=case.event_type,
                film_title=case.film_title,
                source_updated_at=datetime.now(UTC),
                stories=case.stories,
            ),
            case.as_of_date,
        ),
        _SummaryGrader(),
    )

    # resolve: the case the tiebreak exists for — one name, two people TMDB knows by it.
    options = [
        Candidate(
            person_id=16828,
            name="Chris Evans",
            original_name=None,
            known_for_department="Acting",
            popularity=48.0,
            from_search=True,
            credited=False,
            in_change_stream=False,
            known_for_titles=("Captain America: The First Avenger", "Knives Out"),
        ),
        Candidate(
            person_id=1371434,
            name="Chris Evans",
            original_name=None,
            known_for_department="Sound",
            popularity=0.6,
            from_search=True,
            credited=False,
            in_change_stream=False,
            known_for_titles=("The Quiet Hour",),
        ),
    ]
    question = TiebreakQuestion(
        film_title="The Housemaid's Secret",
        film_year=2027,
        story_title="Chris Evans to score Lionsgate thriller 'The Housemaid's Secret'",
        story_text="The composer, whose credits include The Quiet Hour, joins the production.",
        mention=Mention(
            name_as_written="Chris Evans", role="composer", department="Sound", event_type="casting"
        ),
        evidence_span="Chris Evans will score the film",
    )
    resolve = StagePrompt(build_tiebreak_request(question, options), _TiebreakGrader(len(options)))

    print(
        f"  link: {len(rows)} stories, {sum(len(e.candidates.candidates) for *_, e in rows)} "
        f"candidates in all; cluster: {film.title!r}, {len(film_items)} stories; "
        f"summarize: {case.film_title!r}; resolve: {len(options)} options"
    )
    return {"link": link, "cluster": cluster, "summarize": summarize, "resolve": resolve}


# --- part 2: the matrix -----------------------------------------------------------------


@dataclass
class Cell:
    model: str
    stage: str
    effort: Effort | None
    results: list[CallResult] = field(default_factory=list)
    errors: Counter[str] = field(default_factory=Counter)
    accepted: int = 0


def _visible(result: CallResult) -> int:
    return result.usage.output_tokens - (result.thinking_tokens or 0)


async def _run_cell(
    settings: Settings,
    stage_prompt: StagePrompt,
    cell: Cell,
    gate: asyncio.Semaphore,
) -> None:
    """A cell's calls through one gateway, so they share a connection pool as a stage's calls
    do in a run, and the latency measured is not a fresh TLS handshake per call."""
    async with Gateway(settings) as gw:
        completer = gw.for_stage(cell.stage)

        async def one() -> None:
            async with gate:
                try:
                    result = await completer.complete_call(
                        model=cell.model, prompt=stage_prompt.prompt, calls=CallLog()
                    )
                except Exception as exc:  # noqa: BLE001 — every failure is a finding, by type
                    cell.errors[type(exc).__name__] += 1
                    return
            cell.results.append(result)
            if stage_prompt.accepts(result.text):
                cell.accepted += 1

        await asyncio.gather(*(one() for _ in range(CALLS_PER_CELL)))


def _settings_for(base: Settings, stage: str, effort: Effort | None) -> Settings:
    every_stage_on_anthropic = {
        "link_provider": "anthropic",
        "cluster_provider": "anthropic",
        "summary_provider": "anthropic",
        "resolve_provider": "anthropic",
    }
    return base.model_copy(update={**every_stage_on_anthropic, _EFFORT_FIELD[stage]: effort})


def _headroom_for(max_thinking: int) -> int:
    """D-3011.5: twice the most thinking seen, up to the next power of two, at least 1,024."""
    need = max(2 * max_thinking, 1024)
    return 1 << (need - 1).bit_length()


async def probe_matrix(settings: Settings) -> None:
    print(f"\n{'=' * 78}\nPART 2 — stage matrix, through Gateway.for_stage\n{'=' * 78}")
    for model in MODELS:
        headroom = anthropic_adapter.capabilities_for(model).thinking_headroom
        print(f"  {model}: thinking headroom {headroom}")
    prompts = await build_stage_prompts(settings)
    cells = [Cell(m, s, e) for m in MODELS for s in STAGES for e in EFFORTS]
    gate = asyncio.Semaphore(CONCURRENCY)
    await asyncio.gather(
        *(
            _run_cell(_settings_for(settings, c.stage, c.effort), prompts[c.stage], c, gate)
            for c in cells
        )
    )

    header = (
        f"\n  {'model':<18} {'stage':<9} {'effort':<6} {'ok':>4} {'errors':<16} {'trunc':>5} "
        f"{'parse':>5} {'think':>6} {'visible/ceiling':>15} {'p50 ms':>7} {'cost $':>9}"
    )
    print(header)
    print("  " + "-" * (len(header) - 3))
    total_cost = 0.0
    for c in cells:
        rates = rates_for("anthropic", c.model)
        cost = sum(price(r.usage, rates, batch=False) for r in c.results)
        total_cost += cost
        ceiling = prompts[c.stage].prompt.max_tokens
        think = max((r.thinking_tokens or 0 for r in c.results), default=0)
        visible = max((_visible(r) for r in c.results), default=0)
        p50 = statistics.median(r.latency_ms for r in c.results) if c.results else 0
        errors = ",".join(f"{k}x{v}" for k, v in c.errors.items()) or "-"
        print(
            f"  {c.model:<18} {c.stage:<9} {c.effort or 'unset':<6} "
            f"{len(c.results):>2}/{CALLS_PER_CELL} {errors:<16} "
            f"{sum(1 for r in c.results if r.truncated):>5} "
            f"{c.accepted:>3}/{CALLS_PER_CELL} {think:>6} {f'{visible}/{ceiling}':>15} "
            f"{p50:>7.0f} {cost:>9.4f}"
        )

    print("\n  Per model, over its 40 calls (D-3011.5):")
    for model in MODELS:
        mine = [r for c in cells if c.model == model for r in c.results]
        most = max((r.thinking_tokens or 0 for r in mine), default=0)
        print(
            f"    {model:<18} most thinking {most:>6}  -> headroom {_headroom_for(most):>6} "
            f"(configured {anthropic_adapter.capabilities_for(model).thinking_headroom})"
        )
    calls = sum(len(c.results) for c in cells)
    failed = sum(sum(c.errors.values()) for c in cells)
    truncated = sum(1 for c in cells for r in c.results if r.truncated)
    usage = sum((r.usage for c in cells for r in c.results), Usage())
    print(
        f"\n  {calls} returned, {failed} errors, {truncated} truncated; "
        f"{usage}; ${total_cost:.4f} at list prices"
    )


async def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument(
        "--headroom",
        type=int,
        default=None,
        help="override every current model's thinking headroom, for a sizing run",
    )
    parser.add_argument("--skip-capabilities", action="store_true", help="part 2 only")
    args = parser.parse_args()

    if args.headroom is not None:
        anthropic_adapter._CAPABILITIES.update(
            {
                m: replace(anthropic_adapter._CAPABILITIES[m], thinking_headroom=args.headroom)
                for m in MODELS
            }
        )
        print(f"headroom overridden to {args.headroom} for {', '.join(MODELS)}", file=sys.stderr)

    settings = get_settings()
    if not args.skip_capabilities:
        await probe_capabilities(settings.anthropic_api_key.get_secret_value())
    await probe_matrix(settings)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
