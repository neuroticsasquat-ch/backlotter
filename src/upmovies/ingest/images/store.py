"""The bucket behind the image host, through the two calls the images job makes: list, put
(NEU-3106, spec §6.3). The listing carries each file's last-modified time, which is how the job
knows a file's age (NEU-3107, IM-6).

`obstore` is typed, async and has an in-memory store for tests, and this interface keeps the
rest of the job ignorant of it: the job takes an `ImageStore`, a test hands it a `MemoryStore`
wrapped in `ObstoreImageStore`, and production hands it an `S3Store` pointed at R2.

The bucket is the only record of what is stored (IM-6): there is no table, so a run asks the
bucket what it holds every time.
"""

from datetime import datetime
from typing import Protocol

import obstore
from obstore.store import ObjectStore, S3Store

from upmovies.config import Settings, secret_value


class ImageStore(Protocol):
    """What the images job needs of a bucket."""

    async def list_files(self) -> dict[str, datetime]:
        """Every key in the bucket, as the image host names them (`{size}/{file}`), with the
        time it was last written. A file is as old as its last write: storing it again, as a
        renewal does, makes it new."""
        ...

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        """Store `data` under `key` with its content type, replacing what is there."""
        ...


class ObstoreImageStore:
    """An `ImageStore` over any `obstore` store: R2's S3 endpoint in production, a
    `MemoryStore` in tests."""

    def __init__(self, store: ObjectStore) -> None:
        self._store = store

    async def list_files(self) -> dict[str, datetime]:
        files: dict[str, datetime] = {}
        async for batch in obstore.list(self._store, chunk_size=1000):
            files.update((meta["path"], meta["last_modified"]) for meta in batch)
        return files

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        await obstore.put_async(self._store, key, data, attributes={"Content-Type": content_type})


def r2_store(settings: Settings) -> ImageStore:
    """The image host's bucket, through R2's S3 endpoint.

    `region="auto"` is what R2 expects. The credentials have been checked by
    `validate_images_configuration` before any run opens, so a missing one is a bug here.
    """
    endpoint = settings.images_s3_endpoint
    access_key_id = secret_value(settings.images_access_key_id)
    secret_access_key = secret_value(settings.images_secret_access_key)
    assert endpoint and access_key_id and secret_access_key, "images credentials unchecked"
    return ObstoreImageStore(
        S3Store(
            settings.images_bucket,
            endpoint=endpoint,
            access_key_id=access_key_id,
            secret_access_key=secret_access_key,
            region="auto",
        )
    )
