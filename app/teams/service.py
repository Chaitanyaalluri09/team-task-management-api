from collections.abc import Sequence

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.projects.models import Project
from app.tasks.models import Task
from app.teams.access import get_team_access
from app.teams.models import Team, TeamMembership, TeamRole
from app.teams.schemas import MemberAdd, MemberRead, TeamCreate, TeamDetail, TeamRead
from app.users.models import User


async def create_team(session: AsyncSession, user: User, data: TeamCreate) -> Team:
    """Create a team with its creator as manager, in one transaction."""
    team = Team(name=data.name, created_by=user.id)
    session.add(team)
    # Get the new team's ID without committing, so a team can never exist without a manager.
    await session.flush()
    session.add(TeamMembership(team_id=team.id, user_id=user.id, role=TeamRole.MANAGER))
    await session.commit()
    return team


async def list_teams(session: AsyncSession, user: User, limit: int, offset: int) -> Sequence[Team]:
    """List the user's own teams, or every team for an admin."""
    query = select(Team).order_by(Team.id).limit(limit).offset(offset)
    if not user.is_admin:
        query = query.join(TeamMembership).where(TeamMembership.user_id == user.id)
    return (await session.scalars(query)).all()


async def get_team_detail(session: AsyncSession, user: User, team_id: int) -> TeamDetail:
    team = (await get_team_access(session, user, team_id)).team
    # One joined query for all members, instead of one query per member.
    rows = await session.execute(
        select(TeamMembership, User)
        .join(User, User.id == TeamMembership.user_id)
        .where(TeamMembership.team_id == team_id)
        .order_by(User.id)
    )
    members = [to_member(membership, member) for membership, member in rows]
    return TeamDetail(**TeamRead.model_validate(team).model_dump(), members=members)


async def add_member(
    session: AsyncSession, user: User, team_id: int, data: MemberAdd
) -> MemberRead:
    await get_team_access(session, user, team_id, manage=True)
    new_member = await session.scalar(
        select(User).where(User.email == data.email, User.is_active.is_(True))
    )
    if new_member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No active user has this email")

    membership = TeamMembership(team_id=team_id, user_id=new_member.id, role=data.role)
    session.add(membership)
    try:
        await session.commit()
    except IntegrityError as error:
        if "pk_team_memberships" not in str(error.orig):
            raise
        raise HTTPException(status.HTTP_409_CONFLICT, "User is already in this team") from None
    return to_member(membership, new_member)


async def change_role(
    session: AsyncSession, user: User, team_id: int, member_id: int, role: TeamRole
) -> MemberRead:
    await get_team_access(session, user, team_id, manage=True, lock=True)
    membership, member = await get_member(session, team_id, member_id)
    if role != TeamRole.MANAGER:
        await ensure_another_manager(session, membership)
    membership.role = role
    await session.commit()
    return to_member(membership, member)


async def remove_member(session: AsyncSession, user: User, team_id: int, member_id: int) -> None:
    """Remove a member and unassign their tasks in this team, including archived projects."""
    await get_team_access(session, user, team_id, manage=True, lock=True)
    membership, _ = await get_member(session, team_id, member_id)
    await ensure_another_manager(session, membership)
    await session.delete(membership)
    # Delete first: this waits for any assignment in progress, so the update below can see it.
    await session.flush()
    team_projects = select(Project.id).where(Project.team_id == team_id)
    await session.execute(
        update(Task)
        .where(Task.assignee_id == member_id, Task.project_id.in_(team_projects))
        .values(assignee_id=None)
    )
    await session.commit()


async def get_member(
    session: AsyncSession, team_id: int, member_id: int
) -> tuple[TeamMembership, User]:
    result = await session.execute(
        select(TeamMembership, User)
        .join(User, User.id == TeamMembership.user_id)
        .where(TeamMembership.team_id == team_id, TeamMembership.user_id == member_id)
    )
    row = result.one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    return row.TeamMembership, row.User


async def ensure_another_manager(session: AsyncSession, membership: TeamMembership) -> None:
    """Refuse to demote or remove the last manager. The caller must hold the team lock."""
    if membership.role != TeamRole.MANAGER:
        return
    other_manager = await session.scalar(
        select(TeamMembership.user_id)
        .where(
            TeamMembership.team_id == membership.team_id,
            TeamMembership.user_id != membership.user_id,
            TeamMembership.role == TeamRole.MANAGER,
        )
        .limit(1)
    )
    if other_manager is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "A team must keep at least one manager")


def to_member(membership: TeamMembership, user: User) -> MemberRead:
    return MemberRead(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        is_active=user.is_active,
        role=membership.role,
    )
