from typing import NamedTuple

from fastapi import HTTPException, status
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.teams.models import Team, TeamMembership, TeamRole
from app.users.models import User


class TeamAccess(NamedTuple):
    team: Team
    can_manage: bool


async def get_team_access(
    session: AsyncSession,
    user: User,
    team_id: int,
    *,
    manage: bool = False,
    lock: bool = False,
    resource: str = "Team",
) -> TeamAccess:
    """Load a team the user may see. Outsiders get 404; with manage=True, members get 403.

    lock=True makes changes to one team's members run one after another. The role is read after
    the lock is held, so a caller who was demoted while waiting is refused.

    resource names what the caller asked for, so a hidden task looks like a missing task.
    """
    if lock:
        await session.execute(select(Team.id).where(Team.id == team_id).with_for_update())

    result = await session.execute(
        select(Team, TeamMembership.role)
        .outerjoin(
            TeamMembership,
            and_(TeamMembership.team_id == Team.id, TeamMembership.user_id == user.id),
        )
        .where(Team.id == team_id)
    )
    row = result.one_or_none()
    # The same answer for a missing team and a hidden one, so outsiders cannot tell them apart.
    if row is None or (row.role is None and not user.is_admin):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{resource} not found")

    can_manage = user.is_admin or row.role == TeamRole.MANAGER
    if manage and not can_manage:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a team manager can do this")
    return TeamAccess(row.Team, can_manage)
