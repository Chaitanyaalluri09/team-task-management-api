import time

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import TaskCountCache
from app.tasks.models import Task
from tests.conftest import Board

pytestmark = pytest.mark.anyio

PROJECT = 1
# Nothing listens on this port.
UNREACHABLE = "redis://127.0.0.1:1/0"


async def get_counts(board: Board) -> dict[str, int]:
    response = await board.client.get(
        f"/projects/{board.project_id}", headers=board.scene.headers("member")
    )
    assert response.status_code == 200, response.text
    return response.json()["task_counts"]


# The cache alone


async def test_stored_counts_are_returned_until_invalidated(cache: TaskCountCache) -> None:
    empty = await cache.get(PROJECT)
    assert empty.counts is None

    await cache.store(PROJECT, empty.version, {"todo": 1})
    assert (await cache.get(PROJECT)).counts == {"todo": 1}
    assert (await cache.get(PROJECT + 1)).counts is None

    await cache.invalidate(PROJECT)
    assert (await cache.get(PROJECT)).counts is None


async def test_slow_reader_cannot_store_old_counts(cache: TaskCountCache) -> None:
    slow_reader = await cache.get(PROJECT)
    # Meanwhile another request changes a task, commits and invalidates.
    await cache.invalidate(PROJECT)

    await cache.store(PROJECT, slow_reader.version, {"todo": 1})

    assert (await cache.get(PROJECT)).counts is None


async def test_every_entry_expires(cache: TaskCountCache) -> None:
    await cache.invalidate(PROJECT)
    await cache.store(PROJECT, "1", {"todo": 1})

    keys = await cache._redis.keys()

    assert len(keys) == 2
    assert all([await cache._redis.ttl(key) > 0 for key in keys])


# The API with the cache


async def test_second_request_uses_the_cache(board: Board, session: AsyncSession) -> None:
    await board.new_task("manager")
    assert await get_counts(board) == {"todo": 1, "in_progress": 0, "done": 0}

    # Changed behind the API's back, so the cache does not know about it.
    await session.execute(update(Task).values(status="done"))
    await session.commit()

    assert await get_counts(board) == {"todo": 1, "in_progress": 0, "done": 0}


async def test_every_change_to_the_counts_is_visible_at_once(board: Board) -> None:
    assert await get_counts(board) == {"todo": 0, "in_progress": 0, "done": 0}

    task_id = await board.new_task("manager")
    assert await get_counts(board) == {"todo": 1, "in_progress": 0, "done": 0}

    await board.change("manager", task_id, status="done")
    assert await get_counts(board) == {"todo": 0, "in_progress": 0, "done": 1}

    await board.delete("manager", task_id)
    assert await get_counts(board) == {"todo": 0, "in_progress": 0, "done": 0}


async def test_cached_counts_do_not_bypass_permissions(board: Board) -> None:
    await get_counts(board)

    response = await board.client.get(
        f"/projects/{board.project_id}", headers=board.scene.headers("outsider")
    )

    assert response.status_code == 404


# Without Redis


async def test_api_works_while_redis_is_down(
    board: Board, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    broken = TaskCountCache(UNREACHABLE)
    monkeypatch.setattr(board.client._transport.app.state, "cache", broken)

    task_id = await board.new_task("manager")
    assert await get_counts(board) == {"todo": 1, "in_progress": 0, "done": 0}
    assert (await board.change("manager", task_id, status="done")).status_code == 200
    assert await get_counts(board) == {"todo": 0, "in_progress": 0, "done": 1}
    assert (await board.delete("manager", task_id)).status_code == 204

    assert "Redis is unavailable" in caplog.text
    await broken.close()


async def test_lookups_pause_after_a_failure() -> None:
    broken = TaskCountCache(UNREACHABLE)
    await broken.get(PROJECT)

    started = time.perf_counter()
    for _ in range(100):
        await broken.get(PROJECT)

    # Trying Redis each time would take far longer than this.
    assert time.perf_counter() - started < 0.1
    await broken.close()


async def test_failure_while_storing_is_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    """Redis can stop between the lookup and the store of one request."""
    broken = TaskCountCache(UNREACHABLE)

    await broken.store(PROJECT, "0", {"todo": 1})

    assert "Redis is unavailable" in caplog.text
    await broken.close()


async def test_cache_is_optional() -> None:
    cache = TaskCountCache(None)

    await cache.invalidate(PROJECT)
    await cache.store(PROJECT, "0", {"todo": 1})

    assert (await cache.get(PROJECT)).counts is None
    await cache.close()
