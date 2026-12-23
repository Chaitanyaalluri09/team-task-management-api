"""Services translate one expected constraint error each. Any other must not get that message.

The API's validation makes these errors impossible, so the tests skip it with model_construct().
"""

import pytest
from pydantic import SecretStr
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import service as auth
from app.auth.schemas import RegisterRequest
from app.projects import service as projects
from app.projects.schemas import ProjectUpdate
from app.tasks import service as tasks
from app.tasks.schemas import CommentCreate
from app.teams import service as teams
from app.teams.schemas import MemberAdd
from app.users.models import User
from tests.conftest import Board

pytestmark = pytest.mark.anyio


async def test_register(session: AsyncSession) -> None:
    data = RegisterRequest.model_construct(
        email="UPPER@example.com", password=SecretStr("x" * 12), full_name="A"
    )
    with pytest.raises(IntegrityError, match="ck_users_"):
        await auth.register(session, data)


async def test_add_member(board: Board, session: AsyncSession) -> None:
    manager = await session.get(User, board.id("manager"))
    data = MemberAdd.model_construct(email="outsider@example.com", role="owner")
    with pytest.raises(IntegrityError, match="ck_team_memberships_"):
        await teams.add_member(session, manager, board.scene.team_id, data)


async def test_update_project(board: Board, session: AsyncSession) -> None:
    manager = await session.get(User, board.id("manager"))
    data = ProjectUpdate.model_construct(name=None)
    with pytest.raises(IntegrityError, match="null value"):
        await projects.update_project(session, manager, board.project_id, data)


async def test_add_comment(board: Board, session: AsyncSession) -> None:
    task_id = await board.new_task("manager")
    # An admin who is not in the database, so the author does not exist.
    ghost = User(id=999_999, full_name="Ghost", is_admin=True)
    with pytest.raises(IntegrityError, match="fk_comments_author_id_users"):
        await tasks.add_comment(session, ghost, task_id, CommentCreate(body="Hello"))
