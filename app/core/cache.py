import json
import logging
import time
from typing import Annotated, NamedTuple

from fastapi import Depends, Request
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

# How long wrong counts can last if Redis fails between a commit and the invalidation.
COUNTS_TTL_SECONDS = 60
# Much longer than the counts, so a version cannot restart while older counts still exist.
VERSION_TTL_SECONDS = 24 * 60 * 60
TIMEOUT_SECONDS = 0.2
PAUSE_AFTER_FAILURE_SECONDS = 5


class CacheLookup(NamedTuple):
    counts: dict[str, int] | None
    # Pass this to store(). None means that Redis was not available.
    version: str | None


class TaskCountCache:
    """Caches the number of tasks per status for each project.

    Counts are stored together with the project's version, and are valid only while the version is
    unchanged. A change increases the version after its commit. A slow reader may still store old
    counts, but it does so under the old version, so they are never used.

    Redis is optional. Without a URL, or when Redis fails, every lookup is a miss.
    """

    def __init__(self, url: str | None) -> None:
        self._paused_until = 0.0
        self._redis: Redis | None = None
        if url is not None:
            self._redis = Redis.from_url(
                url,
                socket_connect_timeout=TIMEOUT_SECONDS,
                socket_timeout=TIMEOUT_SECONDS,
                # Asking PostgreSQL is quicker than trying again.
                retry=Retry(NoBackoff(), 0),
                decode_responses=True,
            )

    async def get(self, project_id: int) -> CacheLookup:
        """Look up the counts. Call this before reading them from the database."""
        if self._redis is None or time.monotonic() < self._paused_until:
            return CacheLookup(None, None)
        try:
            version, entry = await self._redis.mget(version_key(project_id), counts_key(project_id))
        except RedisError as error:
            self._pause(error)
            return CacheLookup(None, None)

        version = version or "0"
        if entry is not None:
            stored = json.loads(entry)
            if stored["version"] == version:
                return CacheLookup(stored["counts"], version)
        return CacheLookup(None, version)

    async def store(self, project_id: int, version: str | None, counts: dict[str, int]) -> None:
        """Save counts under the version that get() returned before they were read."""
        if self._redis is None or version is None:
            return
        entry = json.dumps({"version": version, "counts": counts})
        try:
            await self._redis.set(counts_key(project_id), entry, ex=COUNTS_TTL_SECONDS)
        except RedisError as error:
            self._pause(error)

    async def invalidate(self, project_id: int) -> None:
        """Stop using the stored counts. Call this only after a successful commit."""
        # This ignores the pause: a missed invalidation would leave wrong counts in use.
        if self._redis is None:
            return
        try:
            async with self._redis.pipeline(transaction=True) as pipeline:
                pipeline.incr(version_key(project_id))
                pipeline.expire(version_key(project_id), VERSION_TTL_SECONDS)
                await pipeline.execute()
        except RedisError as error:
            self._pause(error)

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()

    def _pause(self, error: RedisError) -> None:
        """Skip lookups for a moment, so that not every request waits for the timeout."""
        logger.warning("Redis is unavailable, using PostgreSQL: %s", error)
        self._paused_until = time.monotonic() + PAUSE_AFTER_FAILURE_SECONDS


def version_key(project_id: int) -> str:
    return f"project:{project_id}:task-version"


def counts_key(project_id: int) -> str:
    return f"project:{project_id}:task-counts"


def get_cache(request: Request) -> TaskCountCache:
    return request.app.state.cache


CacheDep = Annotated[TaskCountCache, Depends(get_cache)]
