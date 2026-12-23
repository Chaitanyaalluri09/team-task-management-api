from typing import Any

import pytest
from httpx2 import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.tasks.models import Comment
from tests.conftest import Board

pytestmark = pytest.mark.anyio


async def comment(board: Board, person: str, task_id: int, body: str = "Looks good") -> Response:
    return await board.client.post(
        f"/tasks/{task_id}/comments", json={"body": body}, headers=board.scene.headers(person)
    )


async def list_comments(board: Board, person: str, task_id: int, **params: Any) -> Response:
    return await board.client.get(
        f"/tasks/{task_id}/comments", params=params, headers=board.scene.headers(person)
    )


async def test_team_can_comment_and_outsiders_cannot(board: Board) -> None:
    task_id = await board.new_task("manager")

    for person in ("admin", "manager", "member"):
        response = await comment(board, person, task_id, "  Hello  ")
        assert response.status_code == 201
        assert (response.json()["author_name"], response.json()["body"]) == (person, "Hello")
        assert (await list_comments(board, person, task_id)).status_code == 200
    for hidden in (task_id, 999999):
        assert (await comment(board, "outsider", hidden)).json() == {"detail": "Task not found"}
        assert (await list_comments(board, "outsider", hidden)).status_code == 404


async def test_comments_are_paged_oldest_first(board: Board) -> None:
    task_id, other = await board.new_task("manager"), await board.new_task("manager")
    for body in ("one", "two", "three"):
        await comment(board, "member", task_id, body)
        await comment(board, "member", other, "elsewhere")

    first = (await list_comments(board, "manager", task_id, limit=2)).json()
    second = (
        await list_comments(board, "manager", task_id, limit=2, cursor=first["next_cursor"])
    ).json()

    assert [item["body"] for item in first["items"]] == ["one", "two"]
    assert [item["body"] for item in second["items"]] == ["three"]
    assert second["next_cursor"] is None
    assert (await list_comments(board, "manager", task_id, cursor="abc")).status_code == 422


@pytest.mark.parametrize("body", ["", "   ", "x" * 2001, "nul\x00byte"])
async def test_invalid_comment_is_rejected(board: Board, body: str) -> None:
    task_id = await board.new_task("manager")

    assert (await comment(board, "manager", task_id, body)).status_code == 422


async def test_archived_project_keeps_comments_but_takes_no_new_ones(board: Board) -> None:
    task_id = await board.new_task("manager")
    await comment(board, "member", task_id)
    await board.client.patch(
        f"/projects/{board.project_id}",
        json={"archived": True},
        headers=board.scene.headers("manager"),
    )

    assert (await comment(board, "member", task_id)).status_code == 409
    assert len((await list_comments(board, "member", task_id)).json()["items"]) == 1


async def test_deleting_a_task_deletes_its_comments(board: Board, session: AsyncSession) -> None:
    task_id = await board.new_task("manager")
    await comment(board, "member", task_id)

    assert (await board.delete("manager", task_id)).status_code == 204

    assert await session.scalar(select(func.count()).select_from(Comment)) == 0
