from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Literal, NamedTuple

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import TaskCountCache
from app.projects.models import Project
from app.projects.schemas import (
    ProjectCreate,
    ProjectDetail,
    ProjectRead,
    ProjectUpdate,
    TaskCounts,
)
from app.tasks.models import Task
from app.teams.access import get_team_access
from app.users.models import User


class ProjectAccess(NamedTuple):
    project: Project
    can_manage: bool


async def get_project_access(
    session: AsyncSession,
    user: User,
    project_id: int,
    *,
    manage: bool = False,
    lock: Literal["shared", "exclusive"] | None = None,
    resource: str = "Project",
) -> ProjectAccess:
    """Load a project and check the user's rights in its team.

    Task changes take the shared lock, so they can run together. Project changes take the
    exclusive lock, so a project cannot be archived while one of its tasks is being changed.
    """
    query = select(Project).where(Project.id == project_id)
    if lock is not None:
        query = query.with_for_update(read=lock == "shared")
    project = await session.scalar(query)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{resource} not found")
    access = await get_team_access(session, user, project.team_id, manage=manage, resource=resource)
    return ProjectAccess(project, access.can_manage)


def ensure_not_archived(project: Project) -> None:
    if project.archived_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Project is archived and read-only")


async def create_project(
    session: AsyncSession, user: User, team_id: int, data: ProjectCreate
) -> Project:
    await get_team_access(session, user, team_id, manage=True)
    project = Project(team_id=team_id, **data.model_dump())
    session.add(project)
    await commit_unique_name(session)
    return project


async def list_projects(
    session: AsyncSession,
    user: User,
    team_id: int,
    include_archived: bool,
    limit: int,
    offset: int,
) -> Sequence[Project]:
    await get_team_access(session, user, team_id)
    query = select(Project).where(Project.team_id == team_id)
    if not include_archived:
        query = query.where(Project.archived_at.is_(None))
    return (await session.scalars(query.order_by(Project.id).limit(limit).offset(offset))).all()


async def get_project_detail(
    session: AsyncSession, cache: TaskCountCache, user: User, project_id: int
) -> ProjectDetail:
    # Access is always checked in the database. Only the counts may come from the cache.
    project = (await get_project_access(session, user, project_id)).project
    counts, version = await cache.get(project_id)
    if counts is None:
        counts = await count_tasks(session, project_id)
        await cache.store(project_id, version, counts)
    # A status without tasks has no count, so TaskCounts fills in zero.
    return ProjectDetail(
        **ProjectRead.model_validate(project).model_dump(), task_counts=TaskCounts(**counts)
    )


async def count_tasks(session: AsyncSession, project_id: int) -> dict[str, int]:
    rows = await session.execute(
        select(Task.status, func.count()).where(Task.project_id == project_id).group_by(Task.status)
    )
    return {task_status: count for task_status, count in rows}


async def update_project(
    session: AsyncSession, user: User, project_id: int, data: ProjectUpdate
) -> Project:
    project, _ = await get_project_access(session, user, project_id, manage=True, lock="exclusive")
    changes = data.model_dump(exclude_unset=True)
    archived = changes.pop("archived", None)
    if archived is False:
        project.archived_at = None
    ensure_not_archived(project)

    for field, value in changes.items():
        setattr(project, field, value)
    if archived:
        project.archived_at = datetime.now(UTC)
    await commit_unique_name(session)
    return project


async def commit_unique_name(session: AsyncSession) -> None:
    try:
        await session.commit()
    except IntegrityError as error:
        if "uq_projects_team_id_name" not in str(error.orig):
            raise
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The team already has a project with this name"
        ) from None
