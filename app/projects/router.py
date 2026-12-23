from collections.abc import Sequence

from fastapi import APIRouter, status

from app.auth.dependencies import CurrentUser
from app.core.cache import CacheDep
from app.core.database import SessionDep
from app.core.fields import Limit, Offset, ResourceId
from app.projects import service
from app.projects.models import Project
from app.projects.schemas import ProjectCreate, ProjectDetail, ProjectRead, ProjectUpdate

router = APIRouter(tags=["projects"])


@router.post(
    "/teams/{team_id}/projects", status_code=status.HTTP_201_CREATED, response_model=ProjectRead
)
async def create_project(
    team_id: ResourceId, data: ProjectCreate, user: CurrentUser, session: SessionDep
) -> Project:
    return await service.create_project(session, user, team_id, data)


@router.get("/teams/{team_id}/projects", response_model=list[ProjectRead])
async def list_projects(
    team_id: ResourceId,
    user: CurrentUser,
    session: SessionDep,
    include_archived: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Sequence[Project]:
    return await service.list_projects(session, user, team_id, include_archived, limit, offset)


@router.get("/projects/{project_id}")
async def get_project(
    project_id: ResourceId, user: CurrentUser, session: SessionDep, cache: CacheDep
) -> ProjectDetail:
    return await service.get_project_detail(session, cache, user, project_id)


@router.patch("/projects/{project_id}", response_model=ProjectRead)
async def update_project(
    project_id: ResourceId, data: ProjectUpdate, user: CurrentUser, session: SessionDep
) -> Project:
    return await service.update_project(session, user, project_id, data)
