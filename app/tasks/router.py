from typing import Annotated

from fastapi import APIRouter, Query, status

from app.auth.dependencies import CurrentUser
from app.core.cache import CacheDep
from app.core.database import SessionDep
from app.core.fields import Limit, ResourceId
from app.core.pagination import Cursor, Page
from app.tasks import service
from app.tasks.models import Task
from app.tasks.schemas import (
    CommentCreate,
    CommentRead,
    TaskCreate,
    TaskQuery,
    TaskRead,
    TaskUpdate,
)

router = APIRouter(tags=["tasks"])


@router.post(
    "/projects/{project_id}/tasks", status_code=status.HTTP_201_CREATED, response_model=TaskRead
)
async def create_task(
    project_id: ResourceId,
    data: TaskCreate,
    user: CurrentUser,
    session: SessionDep,
    cache: CacheDep,
) -> Task:
    return await service.create_task(session, cache, user, project_id, data)


@router.get("/projects/{project_id}/tasks")
async def list_tasks(
    project_id: ResourceId,
    params: Annotated[TaskQuery, Query()],
    user: CurrentUser,
    session: SessionDep,
) -> Page[TaskRead]:
    return await service.list_tasks(session, user, project_id, params)


@router.get("/tasks/{task_id}", response_model=TaskRead)
async def get_task(task_id: ResourceId, user: CurrentUser, session: SessionDep) -> Task:
    return await service.get_task(session, user, task_id)


@router.patch("/tasks/{task_id}", response_model=TaskRead)
async def update_task(
    task_id: ResourceId, data: TaskUpdate, user: CurrentUser, session: SessionDep, cache: CacheDep
) -> Task:
    return await service.update_task(session, cache, user, task_id, data)


@router.delete("/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_task(
    task_id: ResourceId, user: CurrentUser, session: SessionDep, cache: CacheDep
) -> None:
    await service.delete_task(session, cache, user, task_id)


@router.post("/tasks/{task_id}/comments", status_code=status.HTTP_201_CREATED)
async def add_comment(
    task_id: ResourceId, data: CommentCreate, user: CurrentUser, session: SessionDep
) -> CommentRead:
    return await service.add_comment(session, user, task_id, data)


@router.get("/tasks/{task_id}/comments")
async def list_comments(
    task_id: ResourceId,
    user: CurrentUser,
    session: SessionDep,
    cursor: Cursor | None = None,
    limit: Limit = 50,
) -> Page[CommentRead]:
    return await service.list_comments(session, user, task_id, cursor, limit)
