"""The inference service's HTTP surface (NEU-3047, spec D-3047.2, D-3047.4).

    POST /score   {"day": "YYYY-MM-DD", "stories": [<row>, …]}
                  → {"stories": [{"id", "news_score", "rejected", "spans", "film_ids",
                     "scores"}, …], "cpu_seconds": <float>, "k": <int>, "cutoff": <float>}
    GET  /health  → each model's name and SHA-256, the load time, current and peak memory

A row is a `spike_ml.contract` story: `id`, `title`, `dek` and `candidates`, each candidate with
`n`, `film_id`, `score` and the catalog fields, and its seed-grade `credits` in
`spike_export.py credits`'s shape. The app builds it with `upmovies.link.premodel`.

No route is public and none needs a token: the service scores text and holds no data. Scoring
is serialized, so `cpu_seconds` is the batch's own, and run off the event loop, so `/health`
answers while a batch is scored.
"""

import asyncio
import os
import resource
import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ml_serve.manifest import DEFAULT_MANIFEST, DEFAULT_MODELS_DIR, load_manifest
from ml_serve.scoring import BadRequest, Scorer


def peak_memory_mb() -> float:
    """The process's peak resident memory: kilobytes on Linux, bytes on macOS."""
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024


def current_memory_mb() -> float | None:
    """The process's resident memory now, from `/proc` (Linux only)."""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
    except OSError:
        return None
    return None


def health_body(scorer: Scorer) -> dict[str, Any]:
    current = current_memory_mb()
    return {
        "status": "ok",
        "models": {
            e.key: {"name": e.name, "sha256": e.sha256, "dir": e.dir}
            for e in scorer.manifest.entries()
        },
        "cutoff": scorer.manifest.cutoff,
        "k": scorer.manifest.k,
        "load_seconds": scorer.load_seconds,
        "memory_mb": round(current) if current is not None else None,
        "peak_memory_mb": round(peak_memory_mb()),
    }


def create_app(scorer: Scorer | None = None) -> Starlette:
    """The app. With no `scorer`, it loads one at start from `ML_MANIFEST` and
    `ML_MODELS_DIR`, and refuses to start when a file is wrong."""
    lock = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        if scorer is None:
            manifest = load_manifest(Path(os.environ.get("ML_MANIFEST", DEFAULT_MANIFEST)))
            root = Path(os.environ.get("ML_MODELS_DIR", DEFAULT_MODELS_DIR))
            app.state.scorer = Scorer.load(manifest, root)
        else:
            app.state.scorer = scorer
        yield

    async def health(request: Request) -> JSONResponse:
        return JSONResponse(health_body(request.app.state.scorer))

    async def score(request: Request) -> JSONResponse:
        live: Scorer = request.app.state.scorer
        try:
            body = await request.json()
            day = str(body["day"])
            stories = list(body["stories"])
        except (ValueError, KeyError, TypeError) as e:
            return JSONResponse({"error": f"bad request body: {e}"}, status_code=400)
        async with lock:
            c0 = time.process_time()
            try:
                scored = await asyncio.to_thread(live.score, day, stories)
            except BadRequest as e:
                return JSONResponse({"error": str(e)}, status_code=400)
            cpu = time.process_time() - c0
        k = live.manifest.k
        return JSONResponse(
            {
                "stories": [s.answer(k) for s in scored],
                "cpu_seconds": round(cpu, 3),
                "k": k,
                "cutoff": live.manifest.cutoff,
            }
        )

    return Starlette(
        routes=[Route("/health", health), Route("/score", score, methods=["POST"])],
        lifespan=lifespan,
    )
