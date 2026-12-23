from typing import Any

import pytest
from httpx2 import AsyncClient, Response
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.users.models import User
from tests.conftest import Scene, add_member

pytestmark = pytest.mark.anyio


class Board:
    """A project in the scene's team. "newcomer" joins as a second ordinary member."""

    def __init__(self, client: AsyncClient, scene: Scene, project_id: int) -> None:
        self.client = client
        self.scene = scene
        self.tasks_url = f"/projects/{project_id}/tasks"

    def id(self, person: str) -> int:
        return self.scene.people[person].id

    async def create(self, person: str, assignee: str | None = None, **fields: Any) -> Response:
        body = {"title": "Fix login"} | fields
        if assignee is not None:
            body["assignee_id"] = self.id(assignee)
        return await self.client.post(self.tasks_url, json=body, headers=self.scene.headers(person))

    async def new_task(self, person: str, assignee: str | None = None) -> int:
        response = await self.create(person, assignee)
        assert response.status_code == 201, response.text
        return response.json()["id"]

    async def get(self, person: str, task_id: int) -> Response:
        return await self.client.get(f"/tasks/{task_id}", headers=self.scene.headers(person))

    async def change(self, person: str, task_id: int, **fields: Any) -> Response:
        return await self.client.patch(
            f"/tasks/{task_id}", json=fields, headers=self.scene.headers(person)
        )

    async def delete(self, person: str, task_id: int) -> Response:
        return await self.client.delete(f"/tasks/{task_id}", headers=self.scene.headers(person))


@pytest.fixture
async def board(client: AsyncClient, scene: Scene) -> Board:
    manager = scene.people["manager"]
    await add_member(client, scene.team_id, manager, scene.people["newcomer"].email)
    response = await client.post(
        f"{scene.url}/projects", json={"name": "Website"}, headers=manager.headers
    )
    return Board(client, scene, response.json()["id"])


# Viewing


async def test_team_can_view_tasks_and_outsiders_cannot(board: Board) -> None:
    task_id = await board.new_task("manager")

    for person in ("admin", "manager", "member"):
        assert (await board.get(person, task_id)).status_code == 200
    hidden, missing = await board.get("outsider", task_id), await board.get("outsider", 999999)
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json() == missing.json()

    headers = board.scene.headers("outsider")
    assert (await board.client.get(board.tasks_url, headers=headers)).status_code == 404
    assert (await board.create("outsider")).status_code == 404
    assert (await board.change("outsider", task_id, status="done")).status_code == 404
    assert (await board.delete("outsider", task_id)).status_code == 404


async def test_task_list_is_paged(board: Board) -> None:
    ids = [await board.new_task("manager") for _ in range(3)]

    response = await board.client.get(
        f"{board.tasks_url}?limit=2&offset=1", headers=board.scene.headers("member")
    )

    assert [task["id"] for task in response.json()] == ids[1:]


# Creating


async def test_new_task_has_defaults_and_ignores_created_by(board: Board) -> None:
    body = (await board.create("member", created_by=board.id("manager"))).json()

    assert (body["status"], body["priority"]) == ("todo", "medium")
    assert (body["due_date"], body["assignee_id"]) == (None, None)
    assert body["created_by"] == board.id("member")


@pytest.mark.parametrize(
    ("person", "assignee", "expected"),
    [
        ("member", None, 201),
        ("member", "member", 201),
        ("member", "newcomer", 403),
        ("manager", "member", 201),
        ("admin", "member", 201),
        ("manager", "outsider", 422),
        ("admin", "admin", 422),
    ],
)
async def test_who_can_assign_a_new_task(
    board: Board, person: str, assignee: str | None, expected: int
) -> None:
    assert (await board.create(person, assignee)).status_code == expected


@pytest.mark.parametrize(
    "fields",
    [
        {"title": " "},
        {"title": "x" * 201},
        {"priority": "urgent"},
        {"due_date": "tomorrow"},
        {"assignee_id": 2**31},
    ],
)
async def test_invalid_task_is_rejected(board: Board, fields: dict) -> None:
    assert (await board.create("manager", **fields)).status_code == 422


# Changing


async def test_update_changes_only_the_fields_sent(board: Board) -> None:
    task_id = await board.new_task("manager", "member")

    dated = (await board.change("manager", task_id, due_date="2027-01-31")).json()
    assert (dated["due_date"], dated["title"]) == ("2027-01-31", "Fix login")
    assert dated["assignee_id"] == board.id("member")

    cleared = (await board.change("manager", task_id, due_date=None, assignee_id=None)).json()
    assert (cleared["due_date"], cleared["assignee_id"]) == (None, None)
    for field in ("title", "status", "priority"):
        assert (await board.change("manager", task_id, **{field: None})).status_code == 422


async def test_managers_and_admins_can_change_any_task(board: Board) -> None:
    task_id = await board.new_task("member")

    for person in ("manager", "admin"):
        response = await board.change(
            person, task_id, title=person, status="done", assignee_id=board.id("newcomer")
        )
        assert (response.status_code, response.json()["title"]) == (200, person)


async def test_creator_can_edit_but_not_assign_to_others(board: Board) -> None:
    task_id = await board.new_task("member")

    assert (await board.change("member", task_id, title="New", status="done")).status_code == 200
    for assignee, expected in [(board.id("member"), 200), (None, 200), (board.id("newcomer"), 403)]:
        response = await board.change("member", task_id, assignee_id=assignee)
        assert response.status_code == expected


async def test_assignee_can_change_only_the_status(board: Board) -> None:
    task_id = await board.new_task("manager", "member")

    assert (await board.change("member", task_id, status="in_progress")).status_code == 200
    refused = await board.change("member", task_id, status="done", title="Mine now")
    assert refused.status_code == 403
    assert (await board.change("member", task_id, assignee_id=None)).status_code == 403
    assert (await board.delete("member", task_id)).status_code == 403

    # The refused request saved nothing, not even the allowed field.
    body = (await board.get("member", task_id)).json()
    assert (body["status"], body["title"]) == ("in_progress", "Fix login")


async def test_unrelated_member_cannot_change_a_task(board: Board) -> None:
    task_id = await board.new_task("manager", "member")

    assert (await board.change("newcomer", task_id, status="done")).status_code == 403
    assert (await board.delete("newcomer", task_id)).status_code == 403


@pytest.mark.parametrize("person", ["member", "manager", "admin"])
async def test_creator_manager_and_admin_can_delete(board: Board, person: str) -> None:
    task_id = await board.new_task("member")

    assert (await board.delete(person, task_id)).status_code == 204
    assert (await board.get(person, task_id)).status_code == 404


async def test_deactivated_member_keeps_tasks_but_gets_no_new_ones(
    board: Board, session: AsyncSession
) -> None:
    kept, other = await board.new_task("manager", "member"), await board.new_task("manager")
    await session.execute(update(User).where(User.id == board.id("member")).values(is_active=False))
    await session.commit()

    # Sending the current assignee back is not a new assignment.
    same = await board.change("manager", kept, title="New", assignee_id=board.id("member"))
    assert (same.status_code, same.json()["assignee_id"]) == (200, board.id("member"))
    new = await board.change("manager", other, assignee_id=board.id("member"))
    assert new.status_code == 422


async def test_removing_a_member_unassigns_only_their_tasks(board: Board) -> None:
    theirs = await board.new_task("manager", "member")
    someone_elses = await board.new_task("manager", "newcomer")

    await board.client.delete(
        board.scene.member_url("member"), headers=board.scene.headers("manager")
    )

    assert (await board.get("manager", theirs)).json()["assignee_id"] is None
    kept = (await board.get("manager", someone_elses)).json()
    assert kept["assignee_id"] == board.id("newcomer")
