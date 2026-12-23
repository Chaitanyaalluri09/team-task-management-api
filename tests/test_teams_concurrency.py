import asyncio
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.teams import service
from app.teams.models import TeamMembership, TeamRole
from app.teams.schemas import TeamCreate
from app.users.models import User

pytestmark = pytest.mark.anyio


async def test_managers_demoting_each_other_leave_one_manager(
    real_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async def demote(by: User, target: User, team_id: int) -> bool:
        async with real_sessions() as session:
            try:
                await service.change_role(session, by, team_id, target.id, TeamRole.MEMBER)
                return True
            except HTTPException:
                return False

    for _ in range(10):
        async with real_sessions() as session:
            first, second = (
                User(email=f"{uuid4().hex}@example.com", password_hash="x", full_name="A")
                for _ in range(2)
            )
            session.add_all([first, second])
            await session.commit()
            team = await service.create_team(session, first, TeamCreate(name="Race"))
            session.add(TeamMembership(team_id=team.id, user_id=second.id, role=TeamRole.MANAGER))
            await session.commit()

        results = await asyncio.gather(
            demote(first, second, team.id), demote(second, first, team.id)
        )

        async with real_sessions() as session:
            managers = await session.scalar(
                select(func.count())
                .select_from(TeamMembership)
                .where(TeamMembership.team_id == team.id, TeamMembership.role == TeamRole.MANAGER)
            )
        assert managers == 1
        assert sorted(results) == [False, True]
