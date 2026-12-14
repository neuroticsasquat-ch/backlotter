"""The committed manifest that pins the served models (NEU-3047, spec D-3047.3).

`ml/models.toml` names, for each of the three models, the directory it sits in under the models
volume, every file the service loads from that directory with its SHA-256, and the parameters
that travel with the model: the classifier's cut-off, the ranker's k, the tagger's label and
threshold. A threshold lives beside its model file, never in the app, so a retrained model and
its cut-off move together.

`verify` is the start-up check: the service refuses to start when a file is missing or its
checksum differs from the manifest's.
"""

import hashlib
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# The service reads the manifest beside its source, and the files under the models volume.
DEFAULT_MANIFEST = Path(__file__).resolve().parents[2] / "models.toml"
DEFAULT_MODELS_DIR = Path("/models")
MODELS = ("news", "ranker", "tagger")


class ManifestError(RuntimeError):
    """A model file is missing, or its checksum is not the manifest's."""


@dataclass(frozen=True)
class ModelFile:
    path: str
    sha256: str


@dataclass(frozen=True)
class ModelEntry:
    """One model: its name, its directory under the volume, its files (the model's own file
    first, whose checksum is the model's), and its parameters."""

    key: str
    name: str
    dir: str
    files: tuple[ModelFile, ...]
    params: Mapping[str, Any] = field(default_factory=dict)

    @property
    def sha256(self) -> str:
        return self.files[0].sha256

    def path(self, root: Path) -> Path:
        return root / self.dir

    def file(self, root: Path, index: int = 0) -> Path:
        return root / self.dir / self.files[index].path


@dataclass(frozen=True)
class Manifest:
    news: ModelEntry
    ranker: ModelEntry
    tagger: ModelEntry

    @property
    def cutoff(self) -> float:
        return float(self.news.params["cutoff"])

    @property
    def k(self) -> int:
        return int(self.ranker.params["k"])

    @property
    def label(self) -> str:
        return str(self.tagger.params["label"])

    @property
    def threshold(self) -> float:
        return float(self.tagger.params["threshold"])

    def entries(self) -> tuple[ModelEntry, ...]:
        return (self.news, self.ranker, self.tagger)


_REQUIRED_PARAMS = {"news": ("cutoff",), "ranker": ("k",), "tagger": ("label", "threshold")}


def parse_manifest(data: Mapping[str, Any]) -> Manifest:
    entries: dict[str, ModelEntry] = {}
    for key in MODELS:
        raw = dict(data.get(key) or {})
        if not raw:
            raise ManifestError(f"the manifest has no [{key}] table")
        files = tuple(ModelFile(path=f["path"], sha256=f["sha256"].lower()) for f in raw["files"])
        if not files:
            raise ManifestError(f"[{key}] names no file")
        params = {k: v for k, v in raw.items() if k not in ("name", "dir", "files")}
        missing = [p for p in _REQUIRED_PARAMS[key] if p not in params]
        if missing:
            raise ManifestError(f"[{key}] is missing {', '.join(missing)}")
        entries[key] = ModelEntry(
            key=key, name=raw["name"], dir=raw["dir"], files=files, params=params
        )
    return Manifest(**entries)


def load_manifest(path: Path = DEFAULT_MANIFEST) -> Manifest:
    with path.open("rb") as f:
        return parse_manifest(tomllib.load(f))


def sha256_of(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def verify(manifest: Manifest, root: Path) -> None:
    """Every file present with the manifest's checksum, or `ManifestError` naming each that is
    not. Reads every byte: the tagger's 781 MB take a few seconds, once, at start."""
    problems = []
    for entry in manifest.entries():
        for f in entry.files:
            path = root / entry.dir / f.path
            if not path.is_file():
                problems.append(f"{entry.key}: {path} is missing")
                continue
            actual = sha256_of(path)
            if actual != f.sha256:
                problems.append(f"{entry.key}: {path} has SHA-256 {actual}, not {f.sha256}")
    if problems:
        raise ManifestError("; ".join(problems))
