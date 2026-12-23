from collections.abc import Sequence

from fastapi import APIRouter, status

from app.auth.dependencies import CurrentUser
from app.core.database import SessionDep
from app.core.fields import Limit, Offset, ResourceId
from app.tasks import service
from app.tasks.models import Task
from app.tasks.schemas import TaskCreate, TaskRead, TaskUpdate

router = APIRouter(tags=["tasks"])


@router.post(
    "/projects/{project_id}/tasks", status_code=status.HTTP_201_CREATED, response_model=TaskRead
)
async def create_task(
    project_id: ResourceId, data: TaskCreate, user: CurrentUser, session: SessionDep
) -> Task:
    return await service.create_task(session, user, project_id, data)


@router.get("/projects/{project_id}/tasks", response_model=list[TaskRead])
async def list_tasks(
    project_id: ResourceId,
    user: CurrentUser,
    session: SessionDep,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Sequence[Task]:
    return await service.list_tasks(session, user, project_id, limit, offset)


@router.get("/tasks/{task_id}", response_model=TaskRead)
async def get_task(task_id: ResourceId, user: CurrentUser, session: SessionDep) -> Task:
    return await service.get_task(session, user, task_id)


@router.patch("/tasks/{task_id}", response_model=TaskRead)
async def update_task(
    task_id: ResourceId, data: TaskUpdate, user: CurrentUser, session: SessionDep
) -> Task:
    return await service.update_task(session, user, task_id, data)


@router.delete("/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_task(task_id: ResourceId, user: CurrentUser, session: SessionDep) -> None:
    await service.delete_task(session, user, task_id)
