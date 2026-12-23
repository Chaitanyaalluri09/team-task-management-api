"""Each test pauses one request just before it commits, then starts a conflicting one."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.cache import TaskCountCache
from app.projects import service as projects
from app.projects.schemas import ProjectCreate, ProjectUpdate
from app.tasks import service as tasks
from app.tasks.models import Task
from app.tasks.schemas import CommentCreate, TaskCreate, TaskUpdate
from app.teams import service as teams
from app.teams.schemas import MemberAdd, TeamCreate
from app.users.models import User

pytestmark = pytest.mark.anyio

NO_CACHE = TaskCountCache(None)

Sessions = async_sessionmaker[AsyncSession]


@dataclass
class Data:
    manager: User
    member: User
    team_id: int
    project_id: int
    task_id: int


@pytest.fixture
async def data(real_sessions: Sessions) -> Data:
    async with real_sessions() as session:
        manager, member = (
            User(email=f"{name}@example.com", password_hash="x", full_name=name)
            for name in ("manager", "member")
        )
        session.add_all([manager, member])
        await session.commit()
        team = await teams.create_team(session, manager, TeamCreate(name="Race"))
        await teams.add_member(session, manager, team.id, MemberAdd(email=member.email))
        project = await projects.create_project(
            session, manager, team.id, ProjectCreate(name="Race")
        )
        task = await tasks.create_task(
            session, NO_CACHE, manager, project.id, TaskCreate(title="Race")
        )
        return Data(manager, member, team.id, project.id, task.id)


@asynccontextmanager
async def paused_before_commit(
    sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[AsyncSession, asyncio.Event, asyncio.Event]]:
    """Give a session whose commit writes the changes, then waits for the second event."""
    written, resume = asyncio.Event(), asyncio.Event()
    async with sessions() as session:
        commit = session.commit

        async def paused_commit() -> None:
            await session.flush()
            written.set()
            await resume.wait()
            await commit()

        monkeypatch.setattr(session, "commit", paused_commit)
        yield session, written, resume


async def test_removal_unassigns_a_task_being_assigned(
    real_sessions: Sessions, data: Data, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with (
        asyncio.timeout(10),
        paused_before_commit(real_sessions, monkeypatch) as (first, written, resume),
        real_sessions() as second,
    ):
        change = TaskUpdate(assignee_id=data.member.id)
        assigning = asyncio.create_task(
            tasks.update_task(first, NO_CACHE, data.manager, data.task_id, change)
        )
        await written.wait()
        removing = asyncio.create_task(
            teams.remove_member(second, data.manager, data.team_id, data.member.id)
        )
        await asyncio.sleep(0.3)
        assert not removing.done()

        resume.set()
        await asyncio.gather(assigning, removing)

    async with real_sessions() as session:
        assert (await session.get(Task, data.task_id)).assignee_id is None


async def test_task_cannot_change_while_its_project_is_being_archived(
    real_sessions: Sessions, data: Data, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with (
        asyncio.timeout(10),
        paused_before_commit(real_sessions, monkeypatch) as (first, written, resume),
        real_sessions() as second,
    ):
        archiving = asyncio.create_task(
            projects.update_project(
                first, data.manager, data.project_id, ProjectUpdate(archived=True)
            )
        )
        await written.wait()
        editing = asyncio.create_task(
            tasks.update_task(
                second, NO_CACHE, data.manager, data.task_id, TaskUpdate(title="Late")
            )
        )
        await asyncio.sleep(0.3)
        assert not editing.done()

        resume.set()
        await archiving
        with pytest.raises(HTTPException) as error:
            await editing
        assert error.value.status_code == 409


async def test_changing_a_task_that_was_just_deleted_gives_404(
    real_sessions: Sessions, data: Data, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with (
        asyncio.timeout(10),
        paused_before_commit(real_sessions, monkeypatch) as (first, written, resume),
        real_sessions() as second,
    ):
        deleting = asyncio.create_task(
            tasks.delete_task(first, NO_CACHE, data.manager, data.task_id)
        )
        await written.wait()
        editing = asyncio.create_task(
            tasks.update_task(
                second, NO_CACHE, data.manager, data.task_id, TaskUpdate(title="Late")
            )
        )
        await asyncio.sleep(0.3)

        resume.set()
        await deleting
        with pytest.raises(HTTPException) as error:
            await editing
        assert error.value.status_code == 404


async def test_commenting_on_a_task_that_was_just_deleted_gives_404(
    real_sessions: Sessions, data: Data, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with (
        asyncio.timeout(10),
        paused_before_commit(real_sessions, monkeypatch) as (first, written, resume),
        real_sessions() as second,
    ):
        deleting = asyncio.create_task(
            tasks.delete_task(first, NO_CACHE, data.manager, data.task_id)
        )
        await written.wait()
        commenting = asyncio.create_task(
            tasks.add_comment(second, data.manager, data.task_id, CommentCreate(body="Late"))
        )
        await asyncio.sleep(0.3)

        resume.set()
        await deleting
        with pytest.raises(HTTPException) as error:
            await commenting
        assert error.value.status_code == 404
