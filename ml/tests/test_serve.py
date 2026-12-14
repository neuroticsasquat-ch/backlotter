"""The inference service (NEU-3047): the manifest, its start-up check, and `/score`.

The real model files are not in the repo, so each test fits a small classifier and ranker of
the served kinds and stands a stub in for the tagger."""

import hashlib
import shutil
import subprocess
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

import joblib
import numpy as np
import pytest
from starlette.testclient import TestClient

from ml_serve.app import create_app
from ml_serve.manifest import (
    DEFAULT_MANIFEST,
    Manifest,
    ManifestError,
    load_manifest,
    parse_manifest,
    verify,
)
from ml_serve.scoring import BadRequest, Scorer
from spike_ml.learn import news_pipeline, rank_matrix, rank_model
from spike_ml.people import CreditBook

DAY = "2026-12-14"
NEWS_TEXTS = [
    ("Dune Part Three casts a new villain", 1),
    ("Dune Part Three begins filming in Budapest", 1),
    ("The Batman Part II sets a release date", 1),
    ("The Batman Part II trailer arrives", 1),
    ("Ten best movies to stream this weekend", 0),
    ("Fans react to the movies streaming this weekend", 0),
    ("Every movie streaming this weekend ranked", 0),
    ("Best movies of the weekend, ranked by fans", 0),
]


def _credits(director: str, cast: Sequence[str]) -> dict:
    return {
        "cast": [{"name": n, "character": None, "order": i} for i, n in enumerate(cast)],
        "crew": [{"name": director, "job": "Director"}],
        "companies": ["Legendary Pictures"],
        "collection": None,
    }


DUNE = {
    "film_id": "f-dune",
    "title": "Dune Part Three",
    "original_title": None,
    "titles": [],
    "year": 2026,
    "director": "Denis Villeneuve",
    "cast": ["Timothee Chalamet"],
    "collection": None,
    "score": 0.4,
    "credits": _credits("Denis Villeneuve", ["Timothee Chalamet", "Zendaya"]),
}
BATMAN = {
    "film_id": "f-batman",
    "title": "The Batman Part II",
    "original_title": None,
    "titles": [],
    "year": 2027,
    "director": "Matt Reeves",
    "cast": ["Robert Pattinson"],
    "collection": None,
    "score": 0.6,
    "credits": _credits("Matt Reeves", ["Robert Pattinson"]),
}
OTHER = {**DUNE, "film_id": "f-other", "title": "Untitled Sequel", "score": 0.1, "credits": None}


def story(sid: str, title: str, *films: dict) -> dict:
    return {
        "id": sid,
        "title": title,
        "dek": "",
        "candidates": [{**f, "n": n} for n, f in enumerate(films, start=1)],
    }


class StubTagger:
    """Names a film when its title is in the text, and records what it was asked."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def __call__(self, texts: Sequence[str]) -> Iterator[list[str]]:
        for text in texts:
            self.asked.append(text)
            yield [t for t in ("Dune Part Three", "The Batman Part II") if t in text]


def _write_models(root: Path) -> Manifest:
    """Fit the two small models, write them and a tagger file, and the manifest naming them."""
    texts, y = zip(*NEWS_TEXTS, strict=True)
    news = news_pipeline("words").fit(list(texts), np.array(y))
    rows = [
        {**story(f"s{i}", t, DUNE, BATMAN), "url": f"s{i}", "day": DAY}
        for i, (t, _) in enumerate(NEWS_TEXTS)
    ]
    book = CreditBook(
        [
            {"film_id": f["film_id"], "days": [DAY], "collection": None, **f["credits"]}
            for f in (DUNE, BATMAN)
        ]
    )
    x, _, owner = rank_matrix(rows, {}, {}, book, people=True)
    target = np.array(
        [
            int((c["film_id"] == "f-dune") == ("Dune" in rows[i]["title"]))
            for i, r in enumerate(rows)
            for c in r["candidates"]
        ]
    )
    assert len(target) == len(owner)
    ranker = rank_model("lr").fit(x, target)
    (root / "news").mkdir(parents=True)
    (root / "ranker").mkdir()
    (root / "tagger").mkdir()
    joblib.dump({"kind": "news", "variant": "words", "pipeline": news}, root / "news/news.joblib")
    joblib.dump(
        {"kind": "rank", "model": ranker, "people": True, "credits": True},
        root / "ranker/people.joblib",
    )
    (root / "tagger/pytorch_model.bin").write_bytes(b"not a real tagger")

    def sha(path: str) -> str:
        return hashlib.sha256((root / path).read_bytes()).hexdigest()

    return parse_manifest(
        {
            "news": {
                "name": "news",
                "dir": "news",
                "cutoff": 0.5,
                "files": [{"path": "news.joblib", "sha256": sha("news/news.joblib")}],
            },
            "ranker": {
                "name": "ranker",
                "dir": "ranker",
                "k": 1,
                "files": [{"path": "people.joblib", "sha256": sha("ranker/people.joblib")}],
            },
            "tagger": {
                "name": "tagger",
                "dir": "tagger",
                "label": "film title",
                "threshold": 0.5,
                "files": [{"path": "pytorch_model.bin", "sha256": sha("tagger/pytorch_model.bin")}],
            },
        }
    )


@pytest.fixture(scope="module")
def models(tmp_path_factory: pytest.TempPathFactory) -> tuple[Manifest, Path]:
    root = tmp_path_factory.mktemp("models")
    return _write_models(root), root


@pytest.fixture(scope="module")
def _loaded(models: tuple[Manifest, Path]) -> tuple[Scorer, StubTagger]:
    """Loaded once: every test only reads the scorer, and each starts with a clean tagger."""
    manifest, root = models
    tagger = StubTagger()
    return Scorer.load(manifest, root, tagger_loader=lambda *_: tagger), tagger


@pytest.fixture
def tagger(_loaded: tuple[Scorer, StubTagger]) -> StubTagger:
    _loaded[1].asked.clear()
    return _loaded[1]


@pytest.fixture
def scorer(_loaded: tuple[Scorer, StubTagger], tagger: StubTagger) -> Scorer:
    return _loaded[0]


def test_the_committed_manifest_pins_the_frozen_models() -> None:
    manifest = load_manifest(DEFAULT_MANIFEST)
    assert manifest.news.sha256 == (
        "d8a28954a52a5884bcd12bb1dcedcf36b546b345581a28d155d8dfa26d5a92ce"
    )
    assert manifest.ranker.sha256 == (
        "be61ce9f24917c3abc160ef4895526d0e1ae3e843ee43129aea3ad2807aad43c"
    )
    assert manifest.tagger.sha256 == (
        "18d4fcc5bc6587766742604482df0bbe9f9213a518002c259a98d0ad36319f82"
    )
    assert (manifest.cutoff, manifest.k) == (0.05117, 2)
    assert (manifest.label, manifest.threshold) == ("film title", 0.5)


def test_verify_names_a_missing_file_and_a_wrong_checksum(
    models: tuple[Manifest, Path], tmp_path: Path
) -> None:
    manifest, root = models
    shutil.copytree(root, tmp_path, dirs_exist_ok=True)
    (tmp_path / "tagger/pytorch_model.bin").write_bytes(b"another file")
    (tmp_path / "ranker/people.joblib").unlink()
    with pytest.raises(ManifestError) as raised:
        verify(manifest, tmp_path)
    assert "tagger" in str(raised.value) and "ranker" in str(raised.value)


def test_the_service_refuses_to_start_on_a_wrong_checksum(tmp_path: Path) -> None:
    """Started as production starts it: the process exits non-zero, and serves nothing."""
    toml = DEFAULT_MANIFEST.read_text()
    manifest = tmp_path / "models.toml"
    manifest.write_text(toml)
    for entry in load_manifest(manifest).entries():
        target = tmp_path / entry.dir
        target.mkdir(exist_ok=True)
        for f in entry.files:
            (target / f.path).write_bytes(b"not the frozen model")
    done = subprocess.run(
        [sys.executable, "-m", "ml_serve", "--manifest", str(manifest), "serve", "--port", "0"],
        env={"ML_MODELS_DIR": str(tmp_path), "PATH": "/usr/bin:/bin", "PYTHONPATH": "src"},
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode != 0
    assert "has SHA-256" in done.stderr


def test_a_classifier_rejection_is_neither_tagged_nor_ranked(
    scorer: Scorer, tagger: StubTagger
) -> None:
    kept = story("a", "Dune Part Three casts a new villain", BATMAN, DUNE)
    rejected = story("b", "Ten best movies to stream this weekend", DUNE)
    out = {s.id: s for s in scorer.score(DAY, [kept, rejected])}
    assert out["b"].rejected and out["b"].film_ids == [] and out["b"].spans == []
    assert not out["a"].rejected
    assert out["a"].spans == ["Dune Part Three"]
    assert out["a"].film_ids[0] == "f-dune"
    assert tagger.asked == ["Dune Part Three casts a new villain"]


def test_the_answer_is_cut_to_the_manifests_k(scorer: Scorer) -> None:
    """A candidate sent with no credits reads as a film with no state, as in the spike."""
    scored = scorer.score(
        DAY, [story("a", "The Batman Part II trailer arrives", DUNE, BATMAN, OTHER)]
    )
    answer = scored[0].answer(scorer.manifest.k)
    assert len(scored[0].film_ids) == 3
    assert answer["film_ids"] == ["f-batman"]
    assert len(answer["scores"]) == 1


def test_given_spans_replace_the_tagger(scorer: Scorer, tagger: StubTagger) -> None:
    rows = [story("a", "Dune Part Three begins filming", DUNE, BATMAN)]
    out = scorer.score(DAY, rows, spans={"a": ["Batman"]}, rank_all=True)
    assert out[0].spans == ["Batman"]
    assert tagger.asked == []


def test_a_story_with_no_candidates_is_a_bad_request(scorer: Scorer) -> None:
    with pytest.raises(BadRequest):
        scorer.score(DAY, [story("a", "Dune Part Three begins filming")])


def test_score_and_health_over_http(scorer: Scorer, models: tuple[Manifest, Path]) -> None:
    with TestClient(create_app(scorer)) as client:
        health = client.get("/health").json()
        assert health["models"]["ranker"]["sha256"] == models[0].ranker.sha256
        assert health["peak_memory_mb"] > 0
        reply = client.post(
            "/score",
            json={"day": DAY, "stories": [story("a", "The Batman Part II sets a date", BATMAN)]},
        )
        assert reply.status_code == 200
        body = reply.json()
        assert body["stories"][0]["id"] == "a"
        assert body["cpu_seconds"] >= 0
        assert client.post("/score", json={"stories": []}).status_code == 400
        bad = client.post("/score", json={"day": DAY, "stories": [story("a", "No films")]})
        assert bad.status_code == 400
