"""Measure Stage-2 clustering accuracy (purity + pairwise dedup) against the labeled
fixture, using the real cluster model. Approach A: in-memory, read-only DB for film
metadata, no DB writes. Run in the container with a real key in .env:

    task shell
    python scripts/validate_clustering.py [tests/fixtures/link/validation_set.json]
    python scripts/validate_clustering.py --provider deepinfra \\
        --model deepseek-ai/DeepSeek-V4-Pro --repeats 3 --raw cluster.jsonl.gz

Prints cluster purity, pairwise precision/recall/F1, event_type agreement, and the
NEU-300 gate verdict, then the run's call summary. Costs one cluster call per scoreable
film. Record the numbers in docs/specs/2026-06-25-neu-300-stage2-cluster-purity-design.md.

**An arm** (NEU-3012). `--provider` and `--model` together run the stage on that pair through
the gateway; with neither, the configured pair, which must be Anthropic
(`upmovies.llm.offline`). A film whose call fails or whose reply does not parse leaves its
stories ungrouped, `parse_ok` is stamped as production stamps it, and the run goes on.
`--run-date` pins the prompt's date, so two arms run either side of midnight send the same
prompt."""

import argparse
import asyncio
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from sqlalchemy import select

from upmovies.catalog.models import Film
from upmovies.config import get_settings
from upmovies.db import SessionLocal
from upmovies.link.cluster import assemble_cluster_payload, parse_cluster_groups
from upmovies.link.metrics import compute_cluster_metrics
from upmovies.link.validation import ValidationItem, load_validation_set
from upmovies.llm import CallLog, Completer, Gateway
from upmovies.llm.offline import CallRecorder, add_arm_arguments, resolve_arm

DEFAULT_FIXTURE = "tests/fixtures/link/validation_set.json"
_SUMMARY_MAX = 500  # mirror cluster.build_cluster_request's _SUMMARY_MAX

# NEU-300 gate (see the spec).
_GREEN = (0.90, 0.80)
_FLOOR = (0.80, 0.65)


def _clustering_rows(items: list[ValidationItem]) -> dict[int, list[ValidationItem]]:
    """Rows that would actually link and thus cluster: 'about' + production-news + has
    an expected film, grouped by expected tmdb_id."""
    by_film: dict[int, list[ValidationItem]] = defaultdict(list)
    for it in items:
        if (
            it.relation == "about"
            and it.is_production_news is not False
            and it.expected_film_tmdb_id is not None
        ):
            by_film[it.expected_film_tmdb_id].append(it)
    return by_film


@dataclass(frozen=True)
class FilmCase:
    """One scoreable film: what the model is shown about it, and the stories it groups."""

    tmdb_id: int
    title: str
    release_date: date | None
    labeled: list[ValidationItem]


@dataclass
class RunResult:
    predicted_clusters: list[set[str]] = field(default_factory=list)
    predicted_types: list[str | None] = field(default_factory=list)
    unparseable: int = 0
    failed: int = 0


async def cluster_run(
    *,
    client: Completer,
    model: str,
    films: list[FilmCase],
    run_date: date,
    max_tokens: int,
    recorder: CallRecorder | None = None,
    run: int = 1,
) -> RunResult:
    """One call per film. A failed call or an unparseable reply leaves the film's stories in no
    predicted cluster, as production leaves them unclustered (D-3012.3)."""
    out = RunResult()
    for film in films:
        new_payload = [
            {"n": i, "title": it.title, "summary": (it.summary or "")[:_SUMMARY_MAX]}
            for i, it in enumerate(film.labeled, start=1)
        ]
        prompt = assemble_cluster_payload(
            film_title=film.title,
            film_year=film.release_date.year if film.release_date else None,
            film_release_date=film.release_date,
            existing_payload=[],
            new_payload=new_payload,
            run_date=run_date,
            max_tokens=max_tokens,
        )
        calls = CallLog()
        try:
            result = await client.complete_call(model=model, prompt=prompt, calls=calls)
        except Exception as exc:
            out.failed += 1
            print(f"WARNING: cluster call failed for tmdb={film.tmdb_id} ({film.title}): {exc!r}")
            groups = None
        else:
            groups = parse_cluster_groups(result.text, n_stories=len(film.labeled))
            calls.set_parse_ok(groups is not None)
            if groups is None:
                out.unparseable += 1
                print(f"WARNING: unparseable cluster response for tmdb={film.tmdb_id} ({film.title})")
        if recorder is not None:
            recorder.add(run, [str(film.tmdb_id)], calls.results)
        if groups is None:
            continue
        assigned: set[str] = set()
        for g in groups:
            cluster: set[str] = set()
            for n in g.story_indices:
                url = film.labeled[n - 1].url
                if url in assigned:
                    continue
                assigned.add(url)
                cluster.add(url)
            if cluster:
                out.predicted_clusters.append(cluster)
                out.predicted_types.append(g.event_type)
    return out


def format_run_report(
    result: RunResult,
    gold_group_by_key: dict[str, str | None],
    gold_type_by_key: dict[str, str | None],
    *,
    n_films: int,
    n_no_film: int,
    n_unlabeled: int,
) -> str:
    m = compute_cluster_metrics(result.predicted_clusters, gold_group_by_key)

    # Secondary (non-gating): predicted new-event type vs the majority gold type of members.
    type_total = type_correct = 0
    for cluster, ptype in zip(result.predicted_clusters, result.predicted_types, strict=True):
        if ptype is None:
            continue
        gold_types = Counter(t for u in cluster if (t := gold_type_by_key.get(u)) is not None)
        majority = max(gold_types, key=lambda k: gold_types[k]) if gold_types else None
        type_total += 1
        if ptype == majority:
            type_correct += 1
    type_agreement = type_correct / type_total if type_total else 0.0

    if m.purity >= _GREEN[0] and m.pairwise_f1 >= _GREEN[1]:
        verdict = "GREEN — good enough; NEU-282 stays deferred (not triggered)."
    elif m.purity >= _FLOOR[0] and m.pairwise_f1 >= _FLOOR[1]:
        verdict = "TUNE — run one cluster-prompt tuning iteration, then re-measure."
    else:
        verdict = "ESCALATE — below floor; scope NEU-282 (embeddings) per the gate."

    lines = [
        "=== STAGE-2 CLUSTERING (gold event_group baseline) ===",
        f"scoreable_films={n_films}  items={m.n_items}",
        f"skipped: {n_no_film} film(s) not in DB, {n_unlabeled} unlabeled row(s), "
        f"{result.unparseable} unparseable, {result.failed} failed call(s)",
        f"purity={m.purity:.3f}",
        f"pairwise: precision={m.pairwise_precision:.3f} recall={m.pairwise_recall:.3f} "
        f"f1={m.pairwise_f1:.3f}  "
        f"(predicted_pairs={m.n_predicted_pairs}, gold_pairs={m.n_gold_pairs})",
        f"event_type agreement (secondary)={type_agreement:.3f} over {type_total} new event(s)",
    ]
    if m.n_gold_pairs < 10:
        lines.append(
            f"NOTE: only {m.n_gold_pairs} gold pair(s) — treat pairwise as DIRECTIONAL; "
            f"prefer keeping NEU-282 deferred."
        )
    lines.append(f"GATE: {verdict}")
    return "\n".join(lines)


async def main(args: argparse.Namespace) -> None:
    settings = get_settings()
    arm = resolve_arm(settings, "cluster", args.provider, args.model)
    print(arm.label())
    print(f"run_date={args.run_date}")
    items = load_validation_set(args.fixture).items
    by_film = _clustering_rows(items)

    async with SessionLocal() as s:
        film_by_tmdb = {f.tmdb_id: f for f in (await s.execute(select(Film))).scalars().all()}

    gold_group_by_key: dict[str, str | None] = {}
    gold_type_by_key: dict[str, str | None] = {}
    films: list[FilmCase] = []
    n_no_film = n_unlabeled = 0
    for tmdb_id, film_items in by_film.items():
        film = film_by_tmdb.get(tmdb_id)
        if film is None:
            n_no_film += 1
            print(f"WARNING: film tmdb={tmdb_id} not in DB; skipping {len(film_items)} row(s)")
            continue
        labeled = [it for it in film_items if it.event_group]
        n_unlabeled += len(film_items) - len(labeled)
        if not labeled:
            continue
        for it in labeled:
            gold_group_by_key[it.url] = it.event_group
            gold_type_by_key[it.url] = it.event_type
        films.append(FilmCase(tmdb_id, film.title, film.release_date, labeled))

    recorder = CallRecorder(arm)
    async with Gateway(settings, overrides={"cluster": arm.provider}) as gw:
        client = gw.for_stage("cluster")
        for run in range(1, args.repeats + 1):
            result = await cluster_run(
                client=client,
                model=arm.model,
                films=films,
                run_date=args.run_date,
                max_tokens=settings.link_cluster_max_tokens,
                recorder=recorder,
                run=run,
            )
            print(f"\n=== run {run} ===")
            print(
                format_run_report(
                    result,
                    gold_group_by_key,
                    gold_type_by_key,
                    n_films=len(films),
                    n_no_film=n_no_film,
                    n_unlabeled=n_unlabeled,
                )
            )
            print(f"\n=== CALLS ===\n{recorder.summary(run).format()}")
    if args.raw:
        recorder.write_raw(args.raw)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("fixture", nargs="?", default=DEFAULT_FIXTURE)
    parser.add_argument(
        "--run-date",
        type=date.fromisoformat,
        default=datetime.now(UTC).date(),
        help="the prompt's run date (default today)",
    )
    add_arm_arguments(parser)
    return parser.parse_args()


if __name__ == "__main__":
    asyncio.run(main(_parse_args()))
