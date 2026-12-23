from base64 import urlsafe_b64encode
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from httpx2 import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.tasks.models import Task
from tests.conftest import Board

pytestmark = pytest.mark.anyio

RANK = {"low": 1, "medium": 2, "high": 3}
JAN, FEB = date(2027, 1, 10), date(2027, 2, 10)


async def list_tasks(board: Board, **params: Any) -> Response:
    return await board.client.get(
        board.tasks_url, params=params, headers=board.scene.headers("member")
    )


async def titles(board: Board, **params: Any) -> list[str]:
    response = await list_tasks(board, **params)
    assert response.status_code == 200, response.text
    return [task["title"] for task in response.json()["items"]]


async def all_pages(board: Board, **params: Any) -> list[int]:
    """Follow next_cursor to the end and return every task ID in the order received."""
    ids: list[int] = []
    cursor: dict[str, str] = {}
    while True:
        body = (await list_tasks(board, **params, **cursor)).json()
        ids += [task["id"] for task in body["items"]]
        assert len(ids) <= 100, "Paging does not end"
        if body["next_cursor"] is None:
            return ids
        assert len(body["items"]) == params["limit"]
        cursor = {"cursor": body["next_cursor"]}


@pytest.fixture
async def tasks(board: Board, session: AsyncSession) -> list[Task]:
    """Twelve tasks with many equal sort values, and some without a due date."""
    start = datetime(2026, 12, 1, tzinfo=UTC)
    tasks = [
        Task(
            project_id=board.project_id,
            title=f"Task {number}",
            priority=("high", "low", "medium")[number % 3],
            due_date=(JAN, None, FEB, JAN)[number % 4],
            created_by=board.id("manager"),
            # Not in ID order, and each time is shared by two tasks.
            created_at=start - timedelta(microseconds=number // 2),
        )
        for number in range(12)
    ]
    session.add_all(tasks)
    await session.commit()
    return tasks


# Sorting and paging


@pytest.mark.parametrize("limit", [1, 5, 12])
@pytest.mark.parametrize("sort", ["created_at", "due_date", "priority"])
async def test_every_task_appears_once_and_in_order(
    board: Board, tasks: list[Task], sort: str, limit: int
) -> None:
    def key(task: Task, no_date: date) -> tuple:
        value = {
            "created_at": task.created_at,
            "due_date": task.due_date or no_date,
            "priority": RANK[task.priority],
        }[sort]
        return value, task.id

    ascending = sorted(tasks, key=lambda task: key(task, date.max))
    descending = sorted(tasks, key=lambda task: key(task, date.min), reverse=True)

    assert await all_pages(board, sort=sort, limit=limit) == [task.id for task in ascending]
    assert await all_pages(board, sort=f"-{sort}", limit=limit) == [task.id for task in descending]


async def test_paging_is_stable_while_tasks_are_added_and_deleted(
    board: Board, tasks: list[Task], session: AsyncSession
) -> None:
    ordered = await all_pages(board, limit=12)
    first = (await list_tasks(board, limit=4)).json()

    # Delete a task already seen, and add one that belongs on the first page.
    await board.delete("manager", ordered[0])
    session.add(
        Task(
            project_id=board.project_id,
            title="Early",
            created_by=board.id("manager"),
            created_at=datetime(2020, 1, 1, tzinfo=UTC),
        )
    )
    await session.commit()

    second = (await list_tasks(board, limit=4, cursor=first["next_cursor"])).json()
    assert [task["id"] for task in second["items"]] == ordered[4:8]


async def test_filters_apply_to_every_page(board: Board, tasks: list[Task]) -> None:
    ids = await all_pages(board, priority="high", sort="-due_date", limit=1)

    assert sorted(ids) == [task.id for task in tasks if task.priority == "high"]


async def test_empty_project_has_no_next_page(board: Board) -> None:
    assert (await list_tasks(board)).json() == {"items": [], "next_cursor": None}


# Filters


async def test_filters(board: Board, session: AsyncSession) -> None:
    common = {"project_id": board.project_id, "created_by": board.id("manager")}
    session.add_all(
        [
            Task(title="Fix Login", status="done", priority="high", due_date=JAN, **common),
            Task(title="Login page", due_date=FEB, assignee_id=board.id("member"), **common),
            Task(title="Reach 50% coverage", priority="high", **common),
            Task(title="Reach 500 users", priority="low", **common),
        ]
    )
    await session.commit()
    fix, page, percent, users = "Fix Login", "Login page", "Reach 50% coverage", "Reach 500 users"

    assert await titles(board, status="done") == [fix]
    assert await titles(board, priority="high") == [fix, percent]
    assert await titles(board, assignee_id=board.id("member")) == [page]
    assert await titles(board, unassigned=True) == [fix, percent, users]
    assert await titles(board, due_from="2027-01-10") == [fix, page]
    assert await titles(board, due_to="2027-01-10") == [fix]
    assert await titles(board, due_from="2027-01-11", due_to="2027-02-10") == [page]
    assert await titles(board, search="login") == [fix, page]
    assert await titles(board, search="50%") == [percent]
    assert await titles(board, search="_") == []
    assert await titles(board, search="login", status="todo") == [page]


@pytest.mark.parametrize(
    "params",
    [
        {"status": "finished"},
        {"sort": "title"},
        {"limit": 0},
        {"limit": 101},
        {"search": " "},
        {"due_from": "tomorrow"},
        {"offset": 10},
        {"statuss": "done"},
    ],
)
async def test_invalid_parameters_are_rejected(board: Board, params: dict) -> None:
    assert (await list_tasks(board, **params)).status_code == 422


# Cursors


def make_cursor(content: str) -> str:
    return urlsafe_b64encode(content.encode()).decode()


@pytest.mark.parametrize(
    "cursor",
    [
        "abc",
        "é",
        make_cursor("not json"),
        make_cursor('["created_at"]'),
        make_cursor('["created_at", "2026-12-01T00:00:00Z", 2147483648]'),
        make_cursor('["created_at", "2026-12-01T00:00:00", 1]'),
        make_cursor('["created_at", "0001-01-01T00:00:00+14:00", 1]'),
        make_cursor('["created_at", "2026-12-01T00:00:00Z", 1, 1]'),
    ],
)
async def test_damaged_cursors_are_rejected(board: Board, cursor: str) -> None:
    # A well-formed cursor of the same kind is accepted.
    valid = make_cursor('["created_at", "2026-12-01T00:00:00Z", 1]')
    assert (await list_tasks(board, cursor=valid)).status_code == 200

    response = await list_tasks(board, cursor=cursor)

    assert (response.status_code, response.json()) == (422, {"detail": "Invalid cursor"})


async def test_cursor_from_another_sort_is_rejected(board: Board, tasks: list[Task]) -> None:
    cursor = (await list_tasks(board, sort="due_date", limit=1)).json()["next_cursor"]

    assert (await list_tasks(board, sort="due_date", cursor=cursor)).status_code == 200
    for sort in ("-due_date", "priority", "created_at"):
        assert (await list_tasks(board, sort=sort, cursor=cursor)).status_code == 422
