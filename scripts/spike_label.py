"""Model labels for the NEU-3031 spike's training data (NEU-3037, spec § *Training data*).

**This costs real API tokens.** Every command reads a `spike_export.py` file and appends to its
`--out`, skipping what is already there, so a stopped run resumes without paying twice. Each
call is appended to `<out>.calls.jsonl` with its tokens, cost and raw reply. Run it in the
container:

    task shell
    python scripts/spike_label.py label --rows spike-data/fixture.jsonl \
        --out spike-data/fixture.labels.jsonl
    python scripts/spike_label.py check --rows spike-data/fixture.jsonl \
        --labels spike-data/fixture.labels.jsonl
    python scripts/spike_label.py label --rows spike-data/training.jsonl \
        --out spike-data/training.labels.jsonl
    python scripts/spike_label.py events --rows spike-data/training.jsonl \
        --labels spike-data/training.labels.jsonl --out spike-data/training.events.jsonl
    python scripts/spike_label.py titles --rows spike-data/fixture.jsonl \
        --labels spike-data/fixture.labels.jsonl --out spike-data/fixture.titles-haiku.jsonl

**`label`.** Sonnet 5.5 answers two questions per story, separately: which candidate film the
story is primarily about (or none), and whether it is production news. It applies no
confidence floor. A story the frozen reject rule rejects is not sent and is labelled not
should-publish, `labelled_by: rule` (its link survival was 0.997, ADR-0033). A story is
**should publish** when it is `about` a candidate and production news (spec § *Vocabulary*).
The candidates are rendered compactly, without genres and with the overview cut short: candidate
lists are the bulk of the input, and the labeller is held to its bar on the fixture whatever
its prompt. The training weeks are labelled with `--max-candidates 20`: their lists average 43
films against the fixture's 7, and the first 20 hold 601 of the 604 films production linked.

**`check`.** The labeller against the fixture's hand labels: should-publish precision and
recall, where a should-publish story counts as found only on its hand-labelled film. Both must
be at least 0.85 before any training week is labelled (spec § *Training data*).

**`events`.** The same labeller groups each film's should-publish stories into events, as
`propose_event_groups.py` does for the fixture. One row per event: `film_id`, `event`, `urls`.

**The hold-out** (NEU-3038, D-3038.6, D-3038.9). `--model` swaps the labeller (Opus 5.5 there);
`--every` sends rule-rejected stories too, so a wrong rule rejection reaches the pool; and
`--project-after 200` projects the spend after the first 200 stories and stops there when the
projection is over `--cap`. `events --labels` also reads the pass-1 page's download
(`stories_rulings.json`), so the events are regrouped on Tom's rulings:

    python scripts/spike_label.py label --rows spike-data/holdout/window.jsonl --every \
        --model claude-opus-5-5 --max-candidates 20 --cap 20 --project-after 200 \
        --out spike-data/holdout/opus.labels.jsonl
    python scripts/spike_label.py events --rows spike-data/holdout/window.jsonl \
        --labels spike-data/holdout/stories_rulings.json --model claude-opus-5-5 \
        --out spike-data/holdout/opus.events.jsonl

**`titles`.** Haiku 5.5 lists the film titles each story names, as written: the ceiling the
`ml/` taggers are compared with (spec D-3031.8). Asked only of the stories title recall is
measured on: the fixture's hand-labelled `about` rows, and the training weeks' should-publish
stories (`--labels` names the training labels).

**`types`** (NEU-3046, `docs/specs/NEU-3046-story-type-classifier.md` D-3046.2, D-3046.3).
Haiku 5.5 reads each story's headline, dek and day, with no candidates, and answers its news
value and its story type. One line per story, `{"url", "production_news", "type"}`. A reply
with an unknown type, or one leaving a story out, gives that story no line, and the next run
asks again. Every story is asked, rule-rejected ones included. **`types-check`** scores the
fixture's labels against its hand labels: news value on the 499 `about` stories with one, which
must agree on at least 0.80, and type, reported only:

    python scripts/spike_label.py types --rows spike-data/fixture.jsonl \
        --out spike-data/types/fixture.types.jsonl --cap 0.5
    python scripts/spike_label.py types-check --rows spike-data/fixture.jsonl \
        --labels spike-data/types/fixture.types.jsonl
    python scripts/spike_label.py types --rows spike-data/archive.jsonl \
        --out spike-data/types/archive.types.jsonl --project-after 1000 --cap 4
"""

import argparse
import asyncio
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from upmovies.config import get_settings
from upmovies.link.cluster import _VALID_TYPES
from upmovies.link.linker import _CLASSIFICATION_RULES, _RETRIEVAL_TERMS
from upmovies.llm import CallLog, Completer, Gateway, Prompt
from upmovies.llm.pricing import price, rates_for
from upmovies.llm.types import CallResult

LABEL_MODEL = "claude-sonnet-5-5"
TITLE_MODEL = "claude-haiku-5-5"
BATCH = 10
CONCURRENCY = 4
NOT_NEWS_CATEGORIES = ("reaction", "roundup", "streaming-move", "interview-quote", "downstream")
# The story types (NEU-3046, D-3046.2): the cluster call's event types for a story with news
# value, and production's five not-news categories and three more for one without.
TYPE_MODEL = "claude-haiku-5-5"
TYPE_BATCH = 20
NEWS_TYPES = tuple(sorted(_VALID_TYPES))
NO_NEWS_TYPES = (*NOT_NEWS_CATEGORIES, "coverage", "not-film", "other-no-news")
STORY_TYPES = (*NEWS_TYPES, *NO_NEWS_TYPES)
TYPE_CHECK_BAR = 0.80

# --- The labelling prompt, built from the link prompt's own parts -----------------------
# The production rules fuse identity and news value ("about" means about the film AND new);
# the labeller answers them apart, so it reuses the news-value test and the identity traps
# verbatim and writes only the two questions around them.

_RULES = _CLASSIFICATION_RULES.format(**_RETRIEVAL_TERMS)
_NEWS_TEST = _RULES[_RULES.index("Core test:") : _RULES.index('- "mention":')].strip()
_TRAPS = _RULES[_RULES.index("Be strict about same-titled") :].strip()

LABEL_INSTRUCTIONS = f"""You label news stories for an upcoming-movies tracker. Each story \
carries its OWN numbered list of candidate tracked films: the lists differ from story to \
story, and candidate 1 in one story's list is a different film from candidate 1 in another's. \
The list is a LEXICAL PREFILTER: a film is in it because its title shares a word with the \
story, which is not evidence that the story is about it.

Answer TWO questions for every story, separately. The answer to one never changes the other.

QUESTION 1 — FILM. Which film is the story primarily about?
- "relation": "about" when the story is primarily about exactly one film in its list, \
WHATEVER its news value: a reaction piece, an interview or a roundup centred on one candidate \
is still "about" it. "mention" when a candidate is only referenced in passing (an aside, one \
entry of a list, a comparison, an actor's other project). "none" when the story is about no \
candidate: unrelated TV, games, people, sports, or a film that is not in the list.
- "film": the "n" of that candidate when "relation" is "about"; otherwise null.
- "untracked_film": true when the story is primarily about a specific FILM that is NOT in its \
list (an untracked film, or a different entry of a candidate's franchise); otherwise false.
A candidate may carry a working or placeholder title ("Untitled ... Film", a sequel number, a \
former title) or a title in another language. When its director, cast, year or overview match \
the film the story names, the story is about that candidate.

Apply these traps to QUESTION 1:
{_TRAPS}

QUESTION 2 — PRODUCTION NEWS. Judge the story itself, whichever film it is about. Is it \
production news: does it announce or confirm something NEW about a film's production — \
casting, a filming start, wrap or status change, a trailer or teaser released, a release date \
set or moved, a major creative or production change (director, studio, format), or a \
release-affecting distribution deal?
- "production_news": true or false for any story primarily about a film, tracked or not; \
null when the story is not about a film at all.
- "category": when "production_news" is false, one of "reaction", "roundup", \
"streaming-move", "interview-quote", "downstream", "other"; otherwise null.

What is NOT production news. {_NEWS_TEST}

A trailer, teaser, clip, poster or first-look image released at or near `as_of_date` is a new \
production fact. A story whose subject is that release is production news even when it leads \
with commentary on it or with how fans reacted; it is a "reaction" only when the release it \
reacts to was reported earlier and the story adds nothing to it. A trade or outlet report that \
a performer is cast, in talks or rumoured for a role is production news; a performer saying \
they WANT a role is not.

The input is a JSON object `{{"as_of_date": <YYYY-MM-DD>, "stories": [...]}}`. `as_of_date` \
is the day the story was judged (UTC): treat it as "today". Each story has an `id`, `title`, \
`summary`, sometimes `published`, and its own `candidates`.

Return ONLY a JSON array, no prose and no markdown, one object per input story:
[{{"id": "<story id>", "relation": "about" | "mention" | "none", "film": <an "n" from that \
story's list, or null>, "untracked_film": true | false, "production_news": true | false | \
null, "category": <category or null>}}]"""

EVENT_INSTRUCTIONS = """You group an upcoming-movies tracker's news stories about ONE film \
into distinct production BEATS — real moments in its life (a casting, a trailer drop, a \
release-date change, filming start or wrap, a director or studio change, etc.). Stories \
reporting the SAME beat share a group; different beats are different groups. Five outlets \
reporting the same casting are ONE beat. A trailer reported across several days by many \
outlets is ONE beat. A later, different performer joining is a different casting beat.

You are given the FILM and its stories over several weeks (each an integer id "n", a \
headline, a short dek and its publication date). Assign every story a short kebab-case beat \
slug naming the beat (e.g. "doctor-doom-casting", "first-trailer", "release-date-shift").

Return ONLY a JSON array — no prose, no markdown — one object per input story:
[{"n": <id>, "beat": "<kebab-slug>"}]"""

TITLE_INSTRUCTIONS = """You extract film titles from news stories. For each story, list \
every title of a FILM (a movie, released or upcoming) that its headline or summary names, \
copied EXACTLY as the story writes it, without quotes around it. Do not list TV series, \
games, books or albums. Do not correct or complete a title. A film named twice is listed \
once. A story naming no film gets an empty list.

The input is a JSON array of stories, each with an `id`, `title` and `summary`. Return ONLY a \
JSON array — no prose, no markdown — one object per input story:
[{"id": "<story id>", "titles": ["<title as written>", ...]}]"""

TYPE_INSTRUCTIONS = f"""You label news stories for an upcoming-movies tracker. You see each \
story's headline, summary and the day it was fetched, and nothing else. Answer TWO questions \
for every story.

QUESTION 1 — PRODUCTION NEWS. Is the story primarily about a FILM (a movie, released or \
upcoming)? If it is not (TV, games, music, books, people, sports, or several films in a list), \
answer null. If it is, does it announce or confirm something NEW about that film's production \
— casting, a filming start, wrap or status change, a trailer or teaser released, a release \
date set or moved, a major creative or production change (director, studio, format), or a \
release-affecting distribution deal? Answer true or false.

What is NOT production news. {_NEWS_TEST}

A trailer, teaser, clip, poster or first-look image released at or near the story's day is a \
new production fact. A story whose subject is that release is production news even when it \
leads with commentary on it or with how fans reacted; it is a "reaction" only when the \
release it reacts to was reported earlier and the story adds nothing to it. A trade or outlet \
report that a performer is cast, in talks or rumoured for a role is production news; a \
performer saying they WANT a role is not.

QUESTION 2 — STORY TYPE. Exactly one of these, by the story's dominant, headline beat.

When "production_news" is true, the beat:
- "announced": a new film is announced, greenlit or set up.
- "casting": a named performer is cast, joins, is in talks or leaves.
- "company_attached" / "company_removed": a studio, distributor or other company boards or \
leaves the film.
- "collection_attached" / "collection_removed": the film is filed under, or taken out of, a \
franchise.
- "production_start" / "production_wrap": filming starts, or wraps.
- "release_date": a new or changed release date for the film itself.
- "trailer": a trailer or teaser video released for the public to watch now.
- "first_look": any other visual reveal: a poster, first-look photo, still, concept art, or \
footage screened at an event.
- "other": another new production fact, such as a director or crew change, a cancellation \
or a trailer announced but not yet released.

When "production_news" is false or null:
- "reaction": cast, crew or fan reactions, praise or enthusiasm about the film.
- "roundup": "everything we know", a release-calendar listicle, or any list of several films.
- "streaming-move": a film already released moves to, or leaves, a streaming service or \
catalogue.
- "interview-quote": interview colour, teases, or talent saying what they hope or want.
- "downstream": an earlier beat re-reported with nothing new.
- "coverage": a review, box office, awards, a festival line-up or a premiere report.
- "not-film": the story is not about a film: TV, games, music, books, people, sports.
- "other-no-news": about a film, with no production news, and none of the above.

A story with "production_news" true takes one of the first list; false or null, the second.

The input is a JSON array of stories, each with an `id`, `day` (YYYY-MM-DD, treat it as \
"today"), `title` and `summary`. Return ONLY a JSON array, no prose and no markdown, one object \
per input story:
[{{"id": "<story id>", "production_news": true | false | null, "type": "<type>"}}]"""


def render_compact(candidates: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """A story's candidates without genres, with the top three cast and the start of the
    overview: enough to tell franchise siblings apart and to place a placeholder title."""
    out = []
    for c in candidates:
        row: dict[str, Any] = {"n": c["n"], "title": c["title"]}
        if c.get("original_title") and c["original_title"] != c["title"]:
            row["original_title"] = c["original_title"]
        for key in ("year", "director", "collection"):
            if c.get(key):
                row[key] = c[key]
        if c.get("cast"):
            row["cast"] = list(c["cast"])[:3]
        if c.get("overview"):
            row["overview"] = c["overview"][:120]
        out.append(row)
    return out


def label_request(
    rows: Sequence[Mapping[str, Any]], *, max_candidates: int | None = None
) -> Prompt:
    stories = []
    for i, row in enumerate(rows, start=1):
        story: dict[str, Any] = {"id": f"s{i}", "title": row["title"], "summary": row["dek"]}
        if row.get("published_at"):
            story["published"] = row["published_at"][:10]
        story["candidates"] = render_compact(row["candidates"][:max_candidates])
        stories.append(story)
    payload = {"as_of_date": rows[0]["day"], "stories": stories}
    return Prompt(
        stable_prefix=LABEL_INSTRUCTIONS,
        user=json.dumps(payload, ensure_ascii=False),
        max_tokens=4096,
    )


def parse_labels(
    raw: str, rows: Sequence[Mapping[str, Any]], *, max_candidates: int | None = None
) -> list[dict[str, Any]]:
    """One label per row, by the reply's `id`. A row the reply leaves out gets no label, and
    is asked again on the next run."""
    decisions = {str(d.get("id")): d for d in json_array(raw)}
    labels = []
    for i, row in enumerate(rows, start=1):
        d = decisions.get(f"s{i}")
        if d is None:
            continue
        # A number past the cap was not shown, so it names no film here either.
        by_n = {c["n"]: c for c in row["candidates"][:max_candidates]}
        film = by_n.get(d.get("film")) if d.get("relation") == "about" else None
        news = d.get("production_news")
        category = d.get("category") if news is False else None
        labels.append(
            {
                "url": row["url"],
                "labelled_by": "model",
                "relation": d.get("relation") if film is not None else _no_film(d),
                "film_id": film["film_id"] if film else None,
                "film_tmdb_id": film["tmdb_id"] if film else None,
                "untracked_film": bool(d.get("untracked_film")),
                "production_news": news if isinstance(news, bool) else None,
                "category": category,
                "should_publish": film is not None and news is True,
            }
        )
    return labels


def _no_film(decision: Mapping[str, Any]) -> str:
    """An `about` naming no number in the story's list is not `about` any candidate."""
    relation = decision.get("relation")
    return "none" if relation == "about" else str(relation)


def rule_label(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "url": row["url"],
        "labelled_by": "rule",
        "relation": None,
        "film_id": None,
        "film_tmdb_id": None,
        "untracked_film": False,
        "production_news": None,
        "category": None,
        "should_publish": False,
    }


def json_array(raw: str) -> list[Any]:
    """The first JSON array in a reply, ignoring prose or a second array after it."""
    start = raw.find("[")
    if start == -1:
        raise json.JSONDecodeError("no JSON array", raw, 0)
    value, _ = json.JSONDecoder().raw_decode(raw[start:])
    if not isinstance(value, list):
        raise json.JSONDecodeError("not a JSON array", raw, start)
    return value


# --- Files ---------------------------------------------------------------------------------


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Split on newlines only: `splitlines` also breaks on U+2028, which story text holds."""
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().split("\n") if line.strip()]


def read_labels(path: Path) -> list[dict[str, Any]]:
    """Labels as JSONL, or the hold-out pass-1 page's download (a JSON object whose `rulings`
    carry `url`, `film_id` and `should_publish`, as a label does)."""
    if path.suffix == ".json":
        return list(json.loads(path.read_text())["rulings"])
    return read_jsonl(path)


def append_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")


def calls_path(out: Path) -> Path:
    return out.with_name(out.name.removesuffix(".jsonl") + ".calls.jsonl")


class Spend:
    """Every call appended to the calls file as it returns, with its cost."""

    def __init__(self, path: Path, provider: str, model: str):
        self.path = path
        self.model = model
        self.rates = rates_for(provider, model)
        self.cost = 0.0
        self.calls = 0

    def record(self, results: Sequence[CallResult], **context: Any) -> None:
        rows = []
        for r in results:
            cost = price(r.usage, self.rates, batch=False)
            self.cost += cost
            self.calls += 1
            rows.append(
                {
                    "model": self.model,
                    **context,
                    "ok": r.ok,
                    "parse_ok": r.parse_ok,
                    "truncated": r.truncated,
                    "usage": asdict(r.usage),
                    "cost_usd": round(cost, 6),
                    "text": r.text,
                }
            )
        append_jsonl(self.path, rows)


def spent(path: Path) -> float:
    return sum(r.get("cost_usd", 0.0) for r in read_jsonl(calls_path(path)))


# --- Commands -------------------------------------------------------------------------


async def _ask(
    client: Completer,
    spend: Spend,
    gate: asyncio.Semaphore,
    *,
    prompt: Prompt,
    context: Mapping[str, Any],
) -> str | None:
    calls = CallLog()
    async with gate:
        try:
            result = await client.complete_call(model=spend.model, prompt=prompt, calls=calls)
        except Exception as exc:
            print(f"call failed ({context}): {exc}", file=sys.stderr)
            spend.record(calls.results, **context)
            return None
    spend.record(calls.results, **context)
    return result.text


async def label(
    rows: list[dict[str, Any]],
    out: Path,
    *,
    cap: float,
    skip_rule: bool = True,
    max_candidates: int | None = None,
    model: str = LABEL_MODEL,
    project_after: int | None = None,
) -> None:
    """`skip_rule=False` asks about rule-rejected stories too: for the fixture check, where
    the bar is the labeller's and the rule is reported apart, and for the hold-out (D-3038.6).

    `project_after` asks about that many stories first, then projects the whole run's spend
    from them and stops when the projection is over `cap` (D-3038.6)."""
    done = {r["url"] for r in read_jsonl(out)}
    todo = [r for r in rows if r["url"] not in done]
    if skip_rule:
        append_jsonl(
            out,
            [rule_label(r) for r in todo if r["candidates"] and r["rule"]["outcome"] == "reject"],
        )
    # A story with no candidate is about no tracked film, as production rejects it (ADR-0009).
    append_jsonl(
        out,
        [{**rule_label(r), "labelled_by": "no-candidates"} for r in todo if not r["candidates"]],
    )
    ask = [
        r for r in todo if r["candidates"] and not (skip_rule and r["rule"]["outcome"] == "reject")
    ]
    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in ask:
        by_day[r["day"]].append(r)
    batches = [
        day_rows[i : i + BATCH]
        for day_rows in by_day.values()
        for i in range(0, len(day_rows), BATCH)
    ]
    print(f"{len(todo)} to label: {len(ask)} to ask in {len(batches)} calls", file=sys.stderr)
    spend = Spend(calls_path(out), "anthropic", model)
    prior = spent(out)
    gate = asyncio.Semaphore(CONCURRENCY)
    settings = get_settings().model_copy(update={"link_effort": None})
    async with Gateway(settings, overrides={"link": "anthropic"}) as gateway:
        client = gateway.for_stage("link")

        async def one(batch: list[dict[str, Any]]) -> None:
            if prior + spend.cost > cap:
                return
            raw = await _ask(
                client,
                spend,
                gate,
                prompt=label_request(batch, max_candidates=max_candidates),
                context={"urls": [r["url"] for r in batch]},
            )
            if raw is None:
                return
            try:
                append_jsonl(out, parse_labels(raw, batch, max_candidates=max_candidates))
            except (json.JSONDecodeError, AttributeError, TypeError) as exc:
                print(f"unparseable reply: {exc}", file=sys.stderr)

        first = first_batches(batches, project_after)
        await asyncio.gather(*(one(b) for b in batches[:first]))
        if first:
            asked = sum(len(b) for b in batches[:first])
            projected = projected_spend(prior, spend.cost, asked, len(ask))
            print(
                f"  {asked} stories for ${spend.cost:.2f}: projected ${projected:.2f} in all",
                file=sys.stderr,
            )
            if projected > cap:
                print(f"stopped: the projection is over the ${cap:.2f} cap", file=sys.stderr)
                return
        for i in range(first, len(batches), 40):
            await asyncio.gather(*(one(b) for b in batches[i : i + 40]))
            print(
                f"  {min(i + 40, len(batches))}/{len(batches)} calls, ${spend.cost:.2f} this run",
                file=sys.stderr,
            )
    if prior + spend.cost > cap:
        print(f"stopped at the ${cap:.2f} cap for this command", file=sys.stderr)
    print(f"spent ${spend.cost:.4f} this run, ${prior + spend.cost:.4f} in all", file=sys.stderr)


def first_batches(batches: Sequence[Sequence[Any]], stories: int | None) -> int:
    """How many batches, from the front, it takes to ask at least `stories` stories; 0 when
    there is no projection to make."""
    if not stories:
        return 0
    asked = 0
    for i, batch in enumerate(batches, start=1):
        asked += len(batch)
        if asked >= stories:
            return i
    return 0


def projected_spend(prior: float, cost: float, asked: int, to_ask: int) -> float:
    """What the whole run will have cost, from what the first `asked` stories did."""
    return prior + (cost / asked * to_ask if asked else 0.0)


def check(
    rows: list[dict[str, Any]], labels: list[dict[str, Any]], *, with_rule: bool = False
) -> dict[str, Any]:
    """Should-publish precision and recall against the hand labels. A should-publish label is
    right only on the hand-labelled film. `with_rule` scores the labelling procedure the
    training weeks get: a rule-rejected story is not should-publish whatever the model said."""
    by_url = {lab["url"]: lab for lab in labels}
    if with_rule:
        by_url |= {r["url"]: rule_label(r) for r in rows if r["rule"]["outcome"] == "reject"}
    tp = fp = fn = unlabelled = 0
    wrong_film = 0
    news_rows = Counter[str]()
    for row in rows:
        hand = row["labels"]
        lab = by_url.get(row["url"])
        if lab is None:
            unlabelled += 1
            continue
        if lab["should_publish"]:
            if hand["should_publish"] and lab["film_tmdb_id"] == hand["film_tmdb_id"]:
                tp += 1
            else:
                fp += 1
                wrong_film += hand["should_publish"]
        if hand["should_publish"] and not (
            lab["should_publish"] and lab["film_tmdb_id"] == hand["film_tmdb_id"]
        ):
            fn += 1
        if hand["relation"] == "about" and lab["film_tmdb_id"] == hand["film_tmdb_id"]:
            agrees = lab["production_news"] == (hand["is_production_news"] is not False)
            news_rows["agree" if agrees else "disagree"] += 1
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {
        "stories": len(rows),
        "unlabelled": unlabelled,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "fp_on_wrong_film": wrong_film,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "news_value_on_about_rows": dict(news_rows),
        "passes": precision >= 0.85 and recall >= 0.85,
    }


async def events(
    rows: list[dict[str, Any]],
    labels: list[dict[str, Any]],
    out: Path,
    *,
    cap: float,
    model: str = LABEL_MODEL,
) -> None:
    by_url = {r["url"]: r for r in rows}
    done = {r["film_id"] for r in read_jsonl(out)}
    by_film: dict[str, list[dict[str, Any]]] = defaultdict(list)
    titles: dict[str, tuple[str, int | None]] = {}
    for lab in labels:
        if lab["should_publish"] and lab["film_id"] not in done:
            row = by_url[lab["url"]]
            by_film[lab["film_id"]].append(row)
            film = next(c for c in row["candidates"] if c["film_id"] == lab["film_id"])
            titles[lab["film_id"]] = (film["title"], film.get("year"))
    print(f"{len(by_film)} films to group", file=sys.stderr)
    spend = Spend(calls_path(out), "anthropic", model)
    prior = spent(out)
    gate = asyncio.Semaphore(CONCURRENCY)
    settings = get_settings().model_copy(update={"link_effort": None})
    async with Gateway(settings, overrides={"link": "anthropic"}) as gateway:
        client = gateway.for_stage("link")

        async def one(film_id: str, stories: list[dict[str, Any]]) -> None:
            stories = sorted(stories, key=lambda r: r.get("published_at") or r["fetched_at"])
            if len(stories) == 1:
                append_jsonl(out, [_event_row(film_id, "only-story", stories)])
                return
            if prior + spend.cost > cap:
                return
            title, year = titles[film_id]
            user = {
                "film": {"title": title, "year": year},
                "stories": [
                    {
                        "n": j,
                        "title": r["title"],
                        "summary": r["dek"],
                        "published": (r.get("published_at") or r["fetched_at"])[:10],
                    }
                    for j, r in enumerate(stories)
                ],
            }
            prompt = Prompt(
                stable_prefix=EVENT_INSTRUCTIONS,
                user=json.dumps(user, ensure_ascii=False),
                max_tokens=4096,
            )
            raw = await _ask(client, spend, gate, prompt=prompt, context={"film_id": film_id})
            if raw is None:
                return
            try:
                beats = {int(d["n"]): str(d["beat"]) for d in json_array(raw)}
            except (json.JSONDecodeError, KeyError, ValueError, TypeError) as exc:
                print(f"unparseable reply for {film_id}: {exc}", file=sys.stderr)
                return
            groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for j, r in enumerate(stories):
                # A story the reply leaves out is an event of its own: it is still should-publish.
                groups[beats.get(j, f"unassigned-{j}")].append(r)
            append_jsonl(out, [_event_row(film_id, b, g) for b, g in groups.items()])

        await asyncio.gather(*(one(f, s) for f, s in by_film.items()))
    print(f"spent ${spend.cost:.4f} this run, ${prior + spend.cost:.4f} in all", file=sys.stderr)


def _event_row(film_id: str, beat: str, stories: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {"film_id": film_id, "event": beat, "urls": sorted(r["url"] for r in stories)}


async def titles(
    rows: list[dict[str, Any]],
    labels: list[dict[str, Any]],
    out: Path,
    *,
    cap: float,
    every: bool = False,
    first: int | None = None,
) -> None:
    """Title recall's population (spec D-3031.8): the fixture's hand-labelled `about` rows,
    and the training weeks' should-publish stories. `every` asks about every row, for the
    archive the taggers are fine-tuned on (NEU-3039, D-3039.16); `first` stops after that
    many stories and projects what the rest would cost."""
    sp = {lab["url"] for lab in labels if lab["should_publish"]}
    about = {
        r["url"]
        for r in rows
        if every or (r["labels"]["relation"] == "about" if "labels" in r else r["url"] in sp)
    }
    done = {r["url"] for r in read_jsonl(out)}
    todo = [r for r in rows if r["url"] in about and r["url"] not in done]
    remaining = len(todo)
    if first is not None:
        todo = todo[:first]
    batches = [todo[i : i + 20] for i in range(0, len(todo), 20)]
    print(f"{len(todo)} stories in {len(batches)} calls", file=sys.stderr)
    spend = Spend(calls_path(out), "anthropic", TITLE_MODEL)
    prior = spent(out)
    gate = asyncio.Semaphore(CONCURRENCY)
    settings = get_settings().model_copy(update={"link_effort": None})
    async with Gateway(settings, overrides={"link": "anthropic"}) as gateway:
        client = gateway.for_stage("link")

        async def one(batch: list[dict[str, Any]]) -> None:
            if prior + spend.cost > cap:
                return
            stories = [
                {"id": f"s{i}", "title": r["title"], "summary": r["dek"]}
                for i, r in enumerate(batch, start=1)
            ]
            prompt = Prompt(
                stable_prefix=TITLE_INSTRUCTIONS,
                user=json.dumps(stories, ensure_ascii=False),
                max_tokens=4096,
            )
            raw = await _ask(client, spend, gate, prompt=prompt, context={"n": len(batch)})
            if raw is None:
                return
            try:
                found = {str(d["id"]): d.get("titles") or [] for d in json_array(raw)}
            except (json.JSONDecodeError, KeyError, TypeError) as exc:
                print(f"unparseable reply: {exc}", file=sys.stderr)
                return
            append_jsonl(
                out,
                [
                    {"url": r["url"], "spans": [str(t) for t in found[f"s{i}"]]}
                    for i, r in enumerate(batch, start=1)
                    if f"s{i}" in found
                ],
            )

        await asyncio.gather(*(one(b) for b in batches))
    print(f"spent ${spend.cost:.4f} this run, ${prior + spend.cost:.4f} in all", file=sys.stderr)
    if first is not None and todo:
        projected = spend.cost / len(todo) * remaining
        print(
            f"projected ${projected:.2f} for all {remaining} stories this run had to label "
            f"(${prior + projected:.2f} with what was spent before)",
            file=sys.stderr,
        )


# --- Story types (NEU-3046) -------------------------------------------------------------


def type_request(rows: Sequence[Mapping[str, Any]]) -> Prompt:
    stories = [
        {"id": f"s{i}", "day": r["day"], "title": r["title"], "summary": r.get("dek") or ""}
        for i, r in enumerate(rows, start=1)
    ]
    return Prompt(
        stable_prefix=TYPE_INSTRUCTIONS,
        user=json.dumps(stories, ensure_ascii=False),
        max_tokens=4096,
    )


def parse_types(raw: str, rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One line per row the reply answers with a known type and a news value of true, false
    or null. Any other row gets no line, and the next run asks again."""
    decisions = {str(d.get("id")): d for d in json_array(raw) if isinstance(d, dict)}
    out = []
    for i, row in enumerate(rows, start=1):
        d = decisions.get(f"s{i}")
        if d is None or d.get("type") not in STORY_TYPES:
            continue
        news = d.get("production_news")
        if news is not None and not isinstance(news, bool):
            continue
        out.append({"url": row["url"], "production_news": news, "type": d["type"]})
    return out


def type_todo(rows: Sequence[Mapping[str, Any]], out: Path) -> list[Mapping[str, Any]]:
    """The rows `out` has no line for yet, each once."""
    done = {r["url"] for r in read_jsonl(out)}
    todo, seen = [], set()
    for r in rows:
        if r["url"] not in done and r["url"] not in seen:
            seen.add(r["url"])
            todo.append(r)
    return todo


def hand_type(hand: Mapping[str, Any]) -> str | None:
    """A fixture story's hand-labelled type: its event type when it is production news, its
    exclusion category when it is not ("other" read as `other-no-news`). None for a story with
    no hand-labelled news value, or a type outside the list."""
    if hand.get("relation") != "about" or hand.get("is_production_news") is None:
        return None
    if hand["is_production_news"]:
        kind = hand.get("event_type")
        return kind if kind in NEWS_TYPES else None
    kind = hand.get("exclusion_category")
    kind = "other-no-news" if kind == "other" else kind
    return kind if kind in NO_NEWS_TYPES else None


def types_check(rows: Sequence[Mapping[str, Any]], labels: Sequence[Mapping[str, Any]]) -> dict:
    """D-3046.3's check: on the fixture's `about` stories with a hand-labelled news value,
    the share whose news value the labeller matches, which must be at least 0.80; and the
    share whose type it matches, reported only."""
    by_url = {lab["url"]: lab for lab in labels}
    news = Counter[str]()
    kinds = Counter[str]()
    confusion = Counter[str]()
    for row in rows:
        hand = row["labels"]
        if hand.get("relation") != "about" or hand.get("is_production_news") is None:
            continue
        lab = by_url.get(row["url"])
        if lab is None:
            news["unlabelled"] += 1
            continue
        news["agree" if lab["production_news"] is hand["is_production_news"] else "disagree"] += 1
        want = hand_type(hand)
        if want is not None:
            kinds["agree" if lab["type"] == want else "disagree"] += 1
            if lab["type"] != want:
                confusion[f"{want} -> {lab['type']}"] += 1
    scored = news["agree"] + news["disagree"] + news["unlabelled"]
    news_agreement = news["agree"] / scored if scored else 0.0
    typed = kinds["agree"] + kinds["disagree"]
    return {
        "stories": scored,
        "news_value": {**news, "agreement": round(news_agreement, 4)},
        "type": {**kinds, "agreement": round(kinds["agree"] / typed, 4) if typed else None},
        "type_confusion": dict(confusion.most_common(15)),
        "passes": news_agreement >= TYPE_CHECK_BAR,
    }


async def types(
    rows: list[dict[str, Any]], out: Path, *, cap: float, project_after: int | None = None
) -> None:
    """Every row's news value and story type from Haiku 5.5, `TYPE_BATCH` stories a call.
    `project_after` projects the whole run's spend after that many stories and stops when the
    projection is over `cap` (D-3046.12)."""
    todo = type_todo(rows, out)
    batches = [todo[i : i + TYPE_BATCH] for i in range(0, len(todo), TYPE_BATCH)]
    print(f"{len(todo)} stories to type in {len(batches)} calls", file=sys.stderr)
    spend = Spend(calls_path(out), "anthropic", TYPE_MODEL)
    prior = spent(out)
    gate = asyncio.Semaphore(CONCURRENCY)
    settings = get_settings().model_copy(update={"link_effort": None})
    async with Gateway(settings, overrides={"link": "anthropic"}) as gateway:
        client = gateway.for_stage("link")

        async def one(batch: Sequence[Mapping[str, Any]]) -> None:
            if prior + spend.cost > cap:
                return
            raw = await _ask(
                client, spend, gate, prompt=type_request(batch), context={"n": len(batch)}
            )
            if raw is None:
                return
            try:
                append_jsonl(out, parse_types(raw, batch))
            except (json.JSONDecodeError, AttributeError, TypeError) as exc:
                print(f"unparseable reply: {exc}", file=sys.stderr)

        first = first_batches(batches, project_after)
        await asyncio.gather(*(one(b) for b in batches[:first]))
        if first:
            asked = sum(len(b) for b in batches[:first])
            projected = projected_spend(prior, spend.cost, asked, len(todo))
            print(
                f"  {asked} stories for ${spend.cost:.2f}: projected ${projected:.2f} in all",
                file=sys.stderr,
            )
            if projected > cap:
                print(f"stopped: the projection is over the ${cap:.2f} cap", file=sys.stderr)
                return
        for i in range(first, len(batches), 40):
            await asyncio.gather(*(one(b) for b in batches[i : i + 40]))
            print(
                f"  {min(i + 40, len(batches))}/{len(batches)} calls, ${spend.cost:.2f} this run",
                file=sys.stderr,
            )
    if prior + spend.cost > cap:
        print(f"stopped at the ${cap:.2f} cap for this command", file=sys.stderr)
    print(f"spent ${spend.cost:.4f} this run, ${prior + spend.cost:.4f} in all", file=sys.stderr)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("label", "check", "events", "titles"):
        p = sub.add_parser(name)
        p.add_argument("--rows", type=Path, required=True, help="a spike_export.py file")
        if name != "label":
            p.add_argument("--labels", type=Path, required=name != "titles")
        if name == "label":
            p.add_argument(
                "--ask-rule-rejected",
                "--every",
                dest="ask_rule_rejected",
                action="store_true",
                help="ask about rule-rejected stories too (the fixture check, the hold-out)",
            )
            p.add_argument(
                "--project-after",
                type=int,
                default=None,
                help="project the spend after this many stories, and stop if over --cap",
            )
            p.add_argument(
                "--max-candidates",
                type=int,
                default=None,
                help="show only each story's first N candidates (the training weeks: 20)",
            )
        if name == "titles":
            p.add_argument(
                "--every", action="store_true", help="every row: the archive (D-3039.16)"
            )
            p.add_argument(
                "--first", type=int, help="label only this many, then project the rest's cost"
            )
        if name in ("label", "events"):
            p.add_argument("--model", default=LABEL_MODEL, help=f"default {LABEL_MODEL}")
        if name != "check":
            p.add_argument("--out", type=Path, required=True)
            p.add_argument(
                "--cap", type=float, default=40.0, help="stop asking past this spend (USD)"
            )
    ty = sub.add_parser("types", help="Haiku 5.5's news value and story type (NEU-3046)")
    ty.add_argument("--rows", type=Path, required=True)
    ty.add_argument("--out", type=Path, required=True)
    ty.add_argument("--cap", type=float, required=True, help="stop asking past this spend (USD)")
    ty.add_argument(
        "--project-after", type=int, help="project the spend after this many, stop if over --cap"
    )
    tc = sub.add_parser("types-check", help="the type labels against the fixture's hand labels")
    tc.add_argument("--rows", type=Path, required=True, help="the fixture")
    tc.add_argument("--labels", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    rows = read_jsonl(args.rows)
    if args.command == "label":
        asyncio.run(
            label(
                rows,
                args.out,
                cap=args.cap,
                skip_rule=not args.ask_rule_rejected,
                max_candidates=args.max_candidates,
                model=args.model,
                project_after=args.project_after,
            )
        )
    elif args.command == "check":
        labels = read_jsonl(args.labels)
        report = {
            "labeller": check(rows, labels),
            "labeller_behind_the_rule": check(rows, labels, with_rule=True),
        }
        print(json.dumps(report, indent=2))
    elif args.command == "types":
        asyncio.run(types(rows, args.out, cap=args.cap, project_after=args.project_after))
    elif args.command == "types-check":
        print(json.dumps(types_check(rows, read_jsonl(args.labels)), indent=2))
    elif args.command == "events":
        asyncio.run(
            events(rows, read_labels(args.labels), args.out, cap=args.cap, model=args.model)
        )
    else:
        labels = read_jsonl(args.labels) if args.labels else []
        asyncio.run(
            titles(rows, labels, args.out, cap=args.cap, every=args.every, first=args.first)
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
