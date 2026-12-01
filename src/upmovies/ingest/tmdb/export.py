"""TMDB's daily movie export, and the diff between two days of it (ADR-0013 as amended
2026-12-01, NEU-2703, NEU-2704).

The export is a **static file, not an endpoint**:

    https://files.tmdb.org/p/exports/movie_ids_MM_DD_YYYY.json.gz

One JSON object per line (`{"adult", "id", "original_title", "popularity", "video"}`), about
1.28 million of them and 28 MB gzipped as of 2026-11-30, published at about 07:17 UTC and kept
for three months. Ported from tvbf's `src/tvbf/tmdb/export.py`, which reads the TV series file
the same way. Three things follow from it being a file:

- **It costs no API request and carries no credential.** `files.tmdb.org` is a static host,
  so this module builds its own unauthenticated client rather than borrowing `TMDBClient`'s.
- **Today's file may not exist yet.** `fetch_movie_export` walks back a day at a time.
- **A download can end early**, and a partial file read as a whole one would make every id
  past the cut look as if it had left the file. `TruncatedExportError` and the plausibility
  floors in `export_is_implausible` are what stand between a bad download and that misreading.

What the sweep wants from two days of it is the diff. Ids in today's file that were not in
yesterday's are the films TMDB created that day (about 700, median of 7 diffs). Ids that left
are a hint that a film may be missing, never proof: a film is **missing** only on a 404, so the
caller spends a request to confirm.

**The ids are held as a bitmap**, one byte per possible id, not as a `set[int]`. A set of
1.28 million ints is about 100 MB, and the diff needs two of them. Ids run to about 1.6
million, so the bitmap is under 2 MB a file.
"""

import gzip
import io
import json
import logging
import zlib
from dataclasses import dataclass, field
from datetime import date, timedelta

import httpx

log = logging.getLogger(__name__)

EXPORT_BASE_URL = "https://files.tmdb.org/p/exports"

# Two covers a run that starts before the day's file is published, with a day in hand for a
# late regeneration. Past that the export is broken, and diffing week-old files would be worse
# than reporting it (tvbf's `_MAX_LOOKBACK_DAYS`).
MAX_LOOKBACK_DAYS = 2

# S3 answers a key that does not exist with 403 unless listing is public, so both mean "not
# published (yet)". Anything else is a real failure and raises.
_NOT_PUBLISHED = (403, 404)

# The export held 1,280,874 ids on 2026-11-30 and grows by about 500 a day. This floor is far
# below any shrink TMDB could plausibly make, and far above what a wrong-shaped or badly cut
# file yields. It is the absolute half of tvbf's two floors.
MIN_EXPORT_IDS = 1_000_000
# The relative half. TMDB does not drop 5% of its films in a day, and a file 5% larger than the
# day before means the day before was the short one: either way the diff would be thousands of
# phantom new or vanished ids.
MIN_EXPORT_RELATIVE = 0.95
# The most new ids a diff may carry. The measured week ran 614 to 892 a day. Each new id costs
# one request from the TMDB budget shared with tvbf (NEU-2688), so a diff past this is refused
# rather than spent, whatever the floors above made of the two files.
MAX_NEW_IDS = 5_000

# An id past this is a malformed line, not a film: a bitmap sized to it would be a huge
# allocation for one bad byte. TMDB's ids are about 1.6 million today.
_MAX_PLAUSIBLE_ID = 50_000_000

_PRESENT = 1
_VIDEO = 2


class TruncatedExportError(ValueError):
    """The export arrived incomplete: the bytes, or the gzip stream inside them."""


class ExportUnavailableError(RuntimeError):
    """No export was published within the lookback."""


def export_url(day: date, *, base_url: str = EXPORT_BASE_URL) -> str:
    """One day's movie export. TMDB's date format is `MM_DD_YYYY`, zero-padded."""
    return f"{base_url.rstrip('/')}/movie_ids_{day:%m_%d_%Y}.json.gz"


@dataclass
class ExportIds:
    """Every id in one day's export, and which of them are `video` entries."""

    day: date
    count: int = 0
    _flags: bytearray = field(default_factory=bytearray, repr=False)

    def __contains__(self, tmdb_id: object) -> bool:
        return (
            isinstance(tmdb_id, int)
            and 0 <= tmdb_id < len(self._flags)
            and bool(self._flags[tmdb_id])
        )

    def is_video(self, tmdb_id: int) -> bool:
        return 0 <= tmdb_id < len(self._flags) and bool(self._flags[tmdb_id] & _VIDEO)

    def add(self, tmdb_id: int, *, video: bool) -> None:
        if tmdb_id >= len(self._flags):
            # Grown in steps, so a file in id order does not reallocate per line.
            self._flags.extend(bytes(max(tmdb_id + 1 - len(self._flags), 1 << 18)))
        if not self._flags[tmdb_id]:
            self.count += 1
        self._flags[tmdb_id] = _PRESENT | (_VIDEO if video else 0)

    def ids(self) -> list[int]:
        """Every id, ascending."""
        return [i for i, flag in enumerate(self._flags) if flag]


def parse_movie_export(raw: bytes, *, day: date) -> ExportIds:
    """Every id in one gzipped JSONL export.

    The gzip stream is read line by line and **to its end**: a stream cut short fails at the
    end with an `EOFError`, and a corrupted one fails its CRC, so a truncated file raises here
    rather than parsing as a short one. A line that will not parse is skipped and counted, as
    tvbf does: losing one film is better than losing the diff, and the count is logged so a
    broadly malformed file does not pass for a healthy one. An export that yields no id
    raises, because nothing downstream can tell an empty list from a complete one.
    """
    export = ExportIds(day=day)
    skipped = 0
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            for line in stream:
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                    tmdb_id = record["id"]
                except (ValueError, KeyError, TypeError):
                    skipped += 1
                    continue
                if (
                    isinstance(tmdb_id, bool)
                    or not isinstance(tmdb_id, int)
                    or not 0 < tmdb_id <= _MAX_PLAUSIBLE_ID
                ):
                    skipped += 1
                    continue
                export.add(tmdb_id, video=record.get("video") is True)
    except (EOFError, gzip.BadGzipFile, zlib.error) as exc:
        raise TruncatedExportError(
            f"the TMDB movie export for {day} did not decompress cleanly: {exc}"
        ) from exc
    if skipped:
        log.warning("movie export for %s: skipped %d unparseable line(s)", day, skipped)
    if not export.count:
        raise ValueError(f"the TMDB movie export for {day} parsed to zero ids")
    return export


def _assert_download_complete(resp: httpx.Response) -> None:
    """Fail a body shorter than the `Content-Length` the host promised. httpx checks this on
    HTTP/1.1 already; the gzip trailer check covers what this cannot."""
    declared = resp.headers.get("content-length")
    encoding = resp.headers.get("content-encoding", "identity").lower()
    if declared is None or encoding not in ("", "identity"):
        return
    if len(resp.content) < int(declared):
        raise TruncatedExportError(
            f"{resp.request.url} returned {len(resp.content)} of {declared} declared bytes"
        )


async def fetch_movie_export(
    client: httpx.AsyncClient,
    *,
    start: date,
    lookback_days: int = MAX_LOOKBACK_DAYS,
    base_url: str = EXPORT_BASE_URL,
) -> ExportIds:
    """The most recent export published on or before `start`, walking back a day at a time."""
    attempted: list[str] = []
    for age in range(lookback_days + 1):
        day = start - timedelta(days=age)
        url = export_url(day, base_url=base_url)
        attempted.append(url)
        resp = await client.get(url)
        if resp.status_code in _NOT_PUBLISHED:
            log.info("movie export for %s is not published (%d)", day, resp.status_code)
            continue
        resp.raise_for_status()
        _assert_download_complete(resp)
        export = parse_movie_export(resp.content, day=day)
        log.info("movie export for %s: %d ids", day, export.count)
        return export
    raise ExportUnavailableError(
        f"no TMDB movie export published in the {lookback_days + 1} days to {start}: {attempted}"
    )


def export_is_implausible(
    current: ExportIds, previous: ExportIds, *, min_ids: int = MIN_EXPORT_IDS
) -> str | None:
    """Why this pair of exports cannot be diffed, or None when it can.

    Both files are held to the absolute floor, and each to 95% of the other. A short
    *current* file would read as thousands of vanished films; a short *previous* one as
    thousands of new ones, each a request.
    """
    for export in (current, previous):
        if export.count < min_ids:
            return (
                f"the {export.day} export carried {export.count} ids, under the floor of {min_ids}"
            )
    for export, other in ((current, previous), (previous, current)):
        if export.count < MIN_EXPORT_RELATIVE * other.count:
            return (
                f"the {export.day} export carried {export.count} ids against {other.count} on "
                f"{other.day}, under {MIN_EXPORT_RELATIVE:.0%} of it"
            )
    return None


@dataclass
class ExportDiff:
    """Two consecutive published exports, and what changed between them."""

    current: ExportIds
    previous: ExportIds
    new_ids: list[int]
    """In `current` and not in `previous`, `video` entries included, ascending."""

    def disappeared(self, tmdb_ids: set[int]) -> list[int]:
        """Those of `tmdb_ids` in the previous export and not in the current one, ascending."""
        return sorted(t for t in tmdb_ids if t in self.previous and t not in self.current)


@dataclass(frozen=True)
class MovieExportSource:
    """Where the sweep reads the export from, and how far it trusts it.

    The defaults are production's. Tests narrow `min_ids`, because a fixture of a million
    lines would cost every run of the suite seconds for nothing the floor's logic needs.
    """

    base_url: str = EXPORT_BASE_URL
    lookback_days: int = MAX_LOOKBACK_DAYS
    min_ids: int = MIN_EXPORT_IDS
    max_new_ids: int = MAX_NEW_IDS
    timeout: float = 120.0

    async def diff(self, *, today: date) -> ExportDiff:
        """Diff the latest published export against the one published before it.

        Raises `TruncatedExportError`, `ExportUnavailableError`, `httpx.HTTPError`, or a
        `ValueError` naming the floor a file failed. The caller treats every one of them the
        same way: no diff today, and nothing written from it.

        A day the diff fails, or a day TMDB publishes late enough that tomorrow's diff starts
        from a later file, leaves that day's new films to the weekly person walk, which finds
        any of them a seed person reaches within the re-walk interval.
        """
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
            current = await fetch_movie_export(
                client, start=today, lookback_days=self.lookback_days, base_url=self.base_url
            )
            previous = await fetch_movie_export(
                client,
                start=current.day - timedelta(days=1),
                lookback_days=self.lookback_days,
                base_url=self.base_url,
            )
        problem = export_is_implausible(current, previous, min_ids=self.min_ids)
        if problem is not None:
            raise ValueError(problem)
        new_ids = [t for t in current.ids() if t not in previous]
        if len(new_ids) > self.max_new_ids:
            raise ValueError(
                f"the {current.day} export carried {len(new_ids)} new ids against "
                f"{previous.day}, over the ceiling of {self.max_new_ids}"
            )
        return ExportDiff(current=current, previous=previous, new_ids=new_ids)
