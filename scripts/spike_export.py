"""Export stories with their candidate sets as JSONL, for the NEU-3031 spike's tooling (NEU-3037).

Every step after this one reads these files rather than the database: the labeller
(`spike_label.py label`), the title-extraction ceiling (`spike_label.py titles`), the `ml/`
project and the exploration report. `ml/` never imports `upmovies` (spec D-3031.15), so this
is where the database ends and the file contract begins. It makes no model call and writes
nothing to the database. Run it in the container:

    task shell
    python scripts/spike_export.py fixture --out spike-data/fixture.jsonl
    python scripts/spike_export.py window --from 2026-11-09 --to 2026-12-07 \
        --out spike-data/training.jsonl
    python scripts/spike_export.py history --before 2026-11-09 --out spike-data/history.jsonl
    python scripts/spike_export.py archive --before 2026-11-09 --out spike-data/archive.jsonl
    python scripts/spike_export.py credits --from 2026-11-09 --to 2026-12-07 \
        --out spike-data/credits.jsonl

**`fixture`** reads `tests/fixtures/link/validation_set.json`, retrieves each story's
candidates from the catalog as of the fixture's `as_of_date` with status history (as
`validate_linking.py --history` does, NEU-3012), without the films ingested after that date,
which are outside the labels' space, and carries the hand labels.

**`history`** reads the stories production linked to a film, fetched before `--before`, less
the fixture's: span labels for fine-tuning the tagger, the linked film's titles found in the
story's text (spec D-3031.8). Production's link is the label, so these are noisier than the
training weeks'. Each row is the story's `url`, `fetched_at`, `title` and `dek`, and the
film's `film_id`, `tmdb_id` and `titles` (title, original title, every alternative title).

**`archive`** (NEU-3039, D-3039.16) reads every production story fetched before `--before`,
linked or not, less the fixture's: `url`, `fetched_at`, `day`, `title`, `dek`, and `film_id`
and `titles` when production linked it. `spike_label.py titles --every` labels its titles.

**`credits`** (NEU-3039, D-3039.1) writes each film's credits as they stood at each day's cut
of `[--from, --to)` and the fixture's day, rewound through
`catalog.film_credit_change` as `replay_arrangement.py` rewinds them: one row per film and
distinct state, with the `days` it holds for, its `cast` (name, character, billing), its `crew`
(director and writers), its production `companies`, `collection` and titles. Only seed-grade
credits (director, writer, top-5 billed cast) have a change history, so only they are exported:
any other credit would read as TMDB holds it today.

**`window`** reads the production stories fetched in `[--from, --to)` and gives each the
candidate set `replay_arrangement.py` would offer it: the index of the day production's link
run judged it, rewound to that run's start, without the films ingested since. A story with no
candidate is kept, marked by an empty list, because production rejects it without a model
(ADR-0009) and the scorers must still count it.

**Hold-out guard.** `window` and `credits` refuse a window reaching 2026-12-07 (spec
D-3031.11) unless `--hold-out` is given, which only the hold-out reading passes (NEU-3038,
D-3038.4):

    python scripts/spike_export.py window --hold-out --from 2026-12-07 --to <E> \
        --out spike-data/holdout/window.jsonl

One row per story:

- `url`, `story_id`, `source`, `title`, `dek`, `fetched_at`, `published_at`, `day` (the UTC
  day the story is judged on, as an ISO date).
- `candidates`: the films offered, best first, each with `n` (its 1-based number in the
  prompt), `film_id`, `tmdb_id`, `title`, `original_title`, `titles` (every searchable title,
  alternatives included), `year`, `director`, `cast`, `collection`, `genres`, the first 300
  characters of `overview` and the retrieval `score`. `scored` is how many films scored
  before the cap.
- `rule`: the frozen reject rule's verdict on that set (`outcome`, `rule`).
- `production` (window only): production's stored verdict (`link_status`, `film_tmdb_id`,
  `link_note`, `decided_by`).
- `labels` (fixture only): the hand labels, and `should_publish`, true when the story is
  `about` its film and production news (spec § *Vocabulary*).
"""

import argparse
import asyncio
import json
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any
from uuid import UUID

from replay_arrangement import (
    HOLD_OUT_START,
    TODAY,
    Credit,
    CreditChange,
    billed,
    check_window,
    credits_at,
    day_start,
    end_of_day,
    replay_days,
    run_starts,
    stored_verdicts,
    window_days,
    without_films_ingested_after,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.catalog.models import (
    Collection,
    Film,
    FilmAlternativeTitle,
    FilmCompanyChange,
    FilmCredit,
    FilmCreditChange,
    FilmProductionCompany,
    Person,
    ProductionCompany,
)
from upmovies.catalog.queries import seed_grade_credit_clause
from upmovies.db import SessionLocal
from upmovies.link.linker import story_dek
from upmovies.link.retrieval.index import CandidateIndex, build_candidate_index
from upmovies.link.retrieval.select import CandidateSet, select_candidates
from upmovies.link.rule import decide
from upmovies.news.models import Story

FIXTURE = Path("tests/fixtures/link/validation_set.json")


def candidate_rows(
    candidates: CandidateSet, tmdb_by_film: Mapping[UUID, int]
) -> list[dict[str, Any]]:
    return [
        {
            "n": n,
            "film_id": str(c.film.film_id),
            "tmdb_id": tmdb_by_film.get(c.film.film_id),
            "title": c.film.title,
            "original_title": c.film.original_title,
            "titles": [t.text for t in c.film.titles],
            "year": c.film.year,
            "director": c.film.director,
            "cast": list(c.film.cast),
            "collection": c.film.collection,
            "genres": list(c.film.genres),
            "overview": (c.film.overview or "")[:300],
            "score": round(c.score, 4),
        }
        for n, c in enumerate(candidates.candidates, start=1)
    ]


def story_row(
    *,
    url: str,
    title: str,
    dek: str,
    index: CandidateIndex,
    tmdb_by_film: Mapping[UUID, int],
) -> dict[str, Any]:
    """The fields every row shares: the story's text, its candidates and the rule's verdict."""
    candidates = select_candidates(
        index, headline=title, dek=dek, threshold=TODAY.threshold, limit=TODAY.limit
    )
    verdict = decide(title, dek, candidates)
    return {
        "url": url,
        "title": title,
        "dek": dek,
        "candidates": candidate_rows(candidates, tmdb_by_film),
        "scored": candidates.over_threshold,
        "rule": {"outcome": verdict.outcome, "rule": verdict.rule},
    }


def should_publish(item: Mapping[str, Any]) -> bool:
    return item["relation"] == "about" and item.get("is_production_news") is not False


async def export_fixture(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text())
    as_of = date.fromisoformat(data["as_of_date"])
    async with SessionLocal() as s:
        films = (await s.execute(select(Film.id, Film.tmdb_id, Film.created_at))).all()
        index = await build_candidate_index(
            s, as_of=as_of, history_at=datetime.combine(as_of, time.max, tzinfo=UTC)
        )
    tmdb_by_film = {f.id: f.tmdb_id for f in films}
    # The labels were written against the catalog of their day: a film ingested since is
    # outside their label space (NEU-1011), and the catalog has grown by thousands since.
    index = without_films_ingested_after(
        index, end_of_day(as_of), {f.id: f.created_at for f in films}
    )
    rows = []
    for item in data["items"]:
        dek = str(item.get("summary", ""))[:500]
        row = story_row(
            url=item["url"], title=item["title"], dek=dek, index=index, tmdb_by_film=tmdb_by_film
        )
        rows.append(
            {
                "source": item["source"],
                "day": as_of.isoformat(),
                **row,
                "labels": {
                    "relation": item["relation"],
                    "film_tmdb_id": item.get("expected_film_tmdb_id"),
                    "is_production_news": item.get("is_production_news"),
                    "exclusion_category": item.get("exclusion_category"),
                    "event_type": item.get("event_type"),
                    "event_group": item.get("event_group"),
                    "untracked_film": bool(item.get("untracked_film")),
                    "should_publish": should_publish(item),
                },
            }
        )
    return rows


async def export_window(start: date, end: date) -> list[dict[str, Any]]:
    lo, hi = day_start(start), day_start(end)
    async with SessionLocal() as s:
        films = (await s.execute(select(Film.id, Film.tmdb_id, Film.created_at))).all()
        stored = await stored_verdicts(s, lo)
        stories = {
            st.id: st
            for st in (
                await s.scalars(select(Story).where(Story.fetched_at >= lo, Story.fetched_at < hi))
            ).all()
        }
    tmdb_by_film = {f.id: f.tmdb_id for f in films}
    ingested = {f.id: f.created_at for f in films}
    window = [v for v in stored if v.fetched_at < hi]
    started = run_starts(stored)
    days = replay_days(window, start, date.fromordinal(end.toordinal() - 1))

    rows = []
    for day in sorted(set(days.values())):
        cut = started.get(day)
        async with SessionLocal() as s:
            index = without_films_ingested_after(
                await build_candidate_index(s, as_of=day, history_at=cut),
                cut or end_of_day(day),
                ingested,
            )
        for verdict in window:
            if days[verdict.story_id] != day:
                continue
            story = stories[verdict.story_id]
            row = story_row(
                url=story.url,
                title=story.title,
                dek=story_dek(story),
                index=index,
                tmdb_by_film=tmdb_by_film,
            )
            rows.append(
                {
                    "story_id": str(story.id),
                    "source": story.source,
                    "fetched_at": story.fetched_at.isoformat(),
                    "published_at": story.published_at.isoformat() if story.published_at else None,
                    "day": day.isoformat(),
                    **row,
                    "production": {
                        "link_status": verdict.link_status,
                        "film_tmdb_id": tmdb_by_film.get(verdict.film_id)
                        if verdict.film_id
                        else None,
                        "link_note": verdict.link_note,
                        "decided_by": story.link_decided_by,
                    },
                }
            )
        print(f"{day}: {sum(1 for d in days.values() if d == day)} stories", file=sys.stderr)
    return rows


def write_jsonl(rows: Sequence[Mapping[str, Any]], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


async def export_history(before: date, fixture: Path) -> list[dict[str, Any]]:
    held_out = {item["url"] for item in json.loads(fixture.read_text())["items"]}
    async with SessionLocal() as session:
        stories = (
            await session.execute(
                select(Story, Film)
                .join(Film, Film.id == Story.film_id)
                .where(Story.link_status == "linked", Story.fetched_at < day_start(before))
                .order_by(Story.fetched_at)
            )
        ).all()
        alternatives: dict[UUID, list[str]] = {}
        for film_id, title in await session.execute(
            select(FilmAlternativeTitle.film_id, FilmAlternativeTitle.title)
        ):
            alternatives.setdefault(film_id, []).append(title)
    return [
        {
            "url": story.url,
            "fetched_at": story.fetched_at.isoformat(),
            "title": story.title,
            "dek": story_dek(story),
            "film_id": str(film.id),
            "tmdb_id": film.tmdb_id,
            "titles": list(
                dict.fromkeys(
                    t
                    for t in (film.title, film.original_title, *alternatives.get(film.id, ()))
                    if t
                )
            ),
        }
        for story, film in stories
        if story.url not in held_out
    ]


# --- Credits rewound to each day (NEU-3039, spec D-3039.1, D-3039.6, D-3039.7) --------------


async def _catalog_credits(
    session: AsyncSession,
) -> tuple[dict[UUID, list[Credit]], dict[UUID, list[CreditChange]]]:
    """Every film's seed-grade credits today (director, writer, top-5 billed cast), the
    production companies as `kind="company"`, and every credit and company change.

    Only seed-grade credits have a change history (`FilmCreditChange`), so only they can be
    rewound. A producer, a composer or the 6th-billed cast member would read as TMDB holds
    them today, which is the leak D-3039.1 removes, so they are not exported."""
    credits: dict[UUID, list[Credit]] = defaultdict(list)
    for film_id, pid, name, kind, job, character, order in await session.execute(
        select(
            FilmCredit.film_id,
            FilmCredit.person_id,
            Person.name,
            FilmCredit.credit_type,
            FilmCredit.job,
            FilmCredit.character,
            FilmCredit.credit_order,
        )
        .join(Person, Person.id == FilmCredit.person_id)
        .where(seed_grade_credit_clause())
    ):
        credits[film_id].append(Credit(film_id, pid, name, kind, job, character, order))
    for film_id, cid, name in await session.execute(
        select(FilmProductionCompany.film_id, ProductionCompany.id, ProductionCompany.name).join(
            ProductionCompany, ProductionCompany.id == FilmProductionCompany.company_id
        )
    ):
        credits[film_id].append(Credit(film_id, cid, name, "company"))
    changes: dict[UUID, list[CreditChange]] = defaultdict(list)
    for film_id, pid, name, kind, job, change, at in await session.execute(
        select(
            FilmCreditChange.film_id,
            FilmCreditChange.person_id,
            Person.name,
            FilmCreditChange.credit_type,
            FilmCreditChange.job,
            FilmCreditChange.change,
            FilmCreditChange.changed_at,
        ).join(Person, Person.id == FilmCreditChange.person_id)
    ):
        changes[film_id].append(CreditChange(film_id, pid, name, kind, job, change, at))
    for film_id, cid, name, change, at in await session.execute(
        select(
            FilmCompanyChange.film_id,
            ProductionCompany.id,
            ProductionCompany.name,
            FilmCompanyChange.change,
            FilmCompanyChange.changed_at,
        ).join(ProductionCompany, ProductionCompany.id == FilmCompanyChange.company_id)
    ):
        changes[film_id].append(CreditChange(film_id, cid, name, "company", None, change, at))
    return credits, changes


def credit_state(credits: Sequence[Credit]) -> dict[str, Any]:
    """A film's credits as the side file writes them: cast in billing order with character,
    the crew by job, the companies by name."""
    crew = sorted(
        (c for c in credits if c.kind == "crew"), key=lambda c: (c.job or "", c.order or 0, c.name)
    )
    return {
        "cast": [
            {"name": c.name, "character": c.character, "order": c.order} for c in billed(credits)
        ],
        "crew": [{"name": c.name, "job": c.job} for c in crew],
        "companies": sorted({c.name for c in credits if c.kind == "company"}),
    }


async def export_credits(start: date, end: date, fixture: Path) -> list[dict[str, Any]]:
    """One row per film and credit state: the film's display fields, its credits as they stood
    at a day's cut, and the `days` that state holds for. A film is listed for a day only when
    that day's index holds it, so the rows are also each day's catalog. The days are the
    window's and the fixture's `as_of_date`, each cut as its stories' candidates were."""
    lo = day_start(start)
    as_of = date.fromisoformat(json.loads(fixture.read_text())["as_of_date"])
    async with SessionLocal() as s:
        films = (await s.execute(select(Film.id, Film.tmdb_id, Film.created_at))).all()
        stored = await stored_verdicts(s, lo)
        credits, changes = await _catalog_credits(s)
        collections = dict(
            (
                await s.execute(
                    select(Film.id, Collection.name).join(
                        Collection, Collection.id == Film.collection_id
                    )
                )
            ).all()
        )
    tmdb_by_film = {f.id: f.tmdb_id for f in films}
    ingested = {f.id: f.created_at for f in films}
    started = run_starts(stored)
    cuts = {as_of: end_of_day(as_of)} | {
        d: started.get(d) or end_of_day(d) for d in window_days(start, end)
    }
    states: dict[tuple[UUID, str], dict[str, Any]] = {}
    for day, cut in sorted(cuts.items()):
        async with SessionLocal() as s:
            index = without_films_ingested_after(
                await build_candidate_index(
                    s,
                    as_of=day,
                    history_at=cut
                    if day != as_of
                    else datetime.combine(as_of, time.max, tzinfo=UTC),
                ),
                cut,
                ingested,
            )
        for film in index.films:
            state = credit_state(
                credits_at(credits.get(film.film_id, ()), changes.get(film.film_id, ()), cut)
            )
            key = (film.film_id, json.dumps(state, sort_keys=True))
            row = states.get(key)
            if row is None:
                row = states[key] = {
                    "film_id": str(film.film_id),
                    "tmdb_id": tmdb_by_film.get(film.film_id),
                    "title": film.title,
                    "original_title": film.original_title,
                    "titles": [t.text for t in film.titles],
                    "year": film.year,
                    "overview": (film.overview or "")[:300],
                    "collection": collections.get(film.film_id),
                    "days": [],
                    **state,
                }
            row["days"].append(day.isoformat())
        print(f"{day}: {index.size} films, cut {cut.isoformat()}", file=sys.stderr)
    return list(states.values())


async def export_archive(before: date, fixture: Path) -> list[dict[str, Any]]:
    """Every story fetched before `before`, less the fixture's: the archive the Haiku title
    labels run over (D-3039.16). A story production linked carries its film's titles."""
    held_out = {item["url"] for item in json.loads(fixture.read_text())["items"]}
    async with SessionLocal() as session:
        stories = (
            await session.execute(
                select(Story, Film)
                .outerjoin(Film, (Film.id == Story.film_id) & (Story.link_status == "linked"))
                .where(Story.fetched_at < day_start(before))
                .order_by(Story.fetched_at, Story.id)
            )
        ).all()
        alternatives: dict[UUID, list[str]] = {}
        for film_id, title in await session.execute(
            select(FilmAlternativeTitle.film_id, FilmAlternativeTitle.title)
        ):
            alternatives.setdefault(film_id, []).append(title)
    return [
        {
            "url": story.url,
            "fetched_at": story.fetched_at.isoformat(),
            "day": story.fetched_at.astimezone(UTC).date().isoformat(),
            "title": story.title,
            "dek": story_dek(story),
            "film_id": str(film.id) if film else None,
            "titles": list(
                dict.fromkeys(
                    t
                    for t in (film.title, film.original_title, *alternatives.get(film.id, ()))
                    if t
                )
            )
            if film
            else [],
        }
        for story, film in stories
        if story.url not in held_out
    ]


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="what", required=True)
    fixture = sub.add_parser("fixture", help="the hand-labelled link fixture")
    fixture.add_argument("--fixture", type=Path, default=FIXTURE)
    fixture.add_argument("--out", type=Path, required=True)
    history = sub.add_parser("history", help="production's linked stories before --before")
    history.add_argument("--before", type=date.fromisoformat, required=True)
    history.add_argument("--fixture", type=Path, default=FIXTURE)
    history.add_argument("--out", type=Path, required=True)
    archive = sub.add_parser("archive", help="every story fetched before --before (D-3039.16)")
    archive.add_argument("--before", type=date.fromisoformat, required=True)
    archive.add_argument("--fixture", type=Path, default=FIXTURE)
    archive.add_argument("--out", type=Path, required=True)
    creds = sub.add_parser("credits", help="credits rewound to each day's cut (D-3039.1)")
    creds.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    creds.add_argument("--to", dest="end", type=date.fromisoformat, required=True)
    creds.add_argument("--fixture", type=Path, default=FIXTURE)
    creds.add_argument("--out", type=Path, required=True)
    window = sub.add_parser("window", help="production stories fetched in [--from, --to)")
    window.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    window.add_argument("--to", dest="end", type=date.fromisoformat, required=True)
    window.add_argument("--out", type=Path, required=True)
    for p in (creds, window):
        p.add_argument(
            "--hold-out",
            action="store_true",
            help="allow a window reaching the hold-out: the hold-out reading only (NEU-3038)",
        )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.what == "fixture":
        rows = asyncio.run(export_fixture(args.fixture))
    elif args.what in ("history", "archive"):
        if day_start(args.before) > HOLD_OUT_START:
            print(f"refused: --before reaches the hold-out ({HOLD_OUT_START:%Y-%m-%d})")
            return 2
        export = export_history if args.what == "history" else export_archive
        rows = asyncio.run(export(args.before, args.fixture))
    elif args.what == "credits":
        try:
            check_window(args.start, args.end, hold_out=args.hold_out)
        except ValueError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 2
        rows = asyncio.run(export_credits(args.start, args.end, args.fixture))
        write_jsonl(rows, args.out)
        print(f"wrote {len(rows)} film credit states to {args.out}")
        return 0
    else:
        try:
            check_window(args.start, args.end, hold_out=args.hold_out)
        except ValueError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 2
        rows = asyncio.run(export_window(args.start, args.end))
    write_jsonl(rows, args.out)
    with_candidates = sum(1 for r in rows if r.get("candidates"))
    print(f"wrote {len(rows)} rows ({with_candidates} with candidates) to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
