from collections.abc import Sequence

from fastapi import APIRouter, status

from app.auth.dependencies import CurrentUser
from app.core.database import SessionDep
from app.core.fields import Limit, Offset, ResourceId
from app.teams import service
from app.teams.models import Team
from app.teams.schemas import (
    MemberAdd,
    MemberRead,
    MemberUpdate,
    TeamCreate,
    TeamDetail,
    TeamRead,
)

router = APIRouter(prefix="/teams", tags=["teams"])


@router.post("", status_code=status.HTTP_201_CREATED, response_model=TeamRead)
async def create_team(data: TeamCreate, user: CurrentUser, session: SessionDep) -> Team:
    return await service.create_team(session, user, data)


@router.get("", response_model=list[TeamRead])
async def list_teams(
    user: CurrentUser, session: SessionDep, limit: Limit = 50, offset: Offset = 0
) -> Sequence[Team]:
    return await service.list_teams(session, user, limit, offset)


@router.get("/{team_id}")
async def get_team(team_id: ResourceId, user: CurrentUser, session: SessionDep) -> TeamDetail:
    return await service.get_team_detail(session, user, team_id)


@router.post("/{team_id}/members", status_code=status.HTTP_201_CREATED)
async def add_member(
    team_id: ResourceId, data: MemberAdd, user: CurrentUser, session: SessionDep
) -> MemberRead:
    return await service.add_member(session, user, team_id, data)


@router.patch("/{team_id}/members/{user_id}")
async def change_role(
    team_id: ResourceId,
    user_id: ResourceId,
    data: MemberUpdate,
    user: CurrentUser,
    session: SessionDep,
) -> MemberRead:
    return await service.change_role(session, user, team_id, user_id, data.role)


@router.delete("/{team_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    team_id: ResourceId, user_id: ResourceId, user: CurrentUser, session: SessionDep
) -> None:
    await service.remove_member(session, user, team_id, user_id)
