from typing import Any, NamedTuple

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, Date, case, delete, func, literal_column, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from app.core.cache import TaskCountCache
from app.core.pagination import Page, Sort, paginate
from app.projects.models import Project
from app.projects.service import ensure_not_archived, get_project_access
from app.tasks.models import Comment, Task, TaskPriority
from app.tasks.schemas import (
    CommentCreate,
    CommentRead,
    TaskCreate,
    TaskQuery,
    TaskRead,
    TaskSort,
    TaskUpdate,
)
from app.teams.models import TeamMembership
from app.users.models import User


class TaskAccess(NamedTuple):
    task: Task
    project: Project
    can_manage: bool


async def get_task_access(
    session: AsyncSession, user: User, task_id: int, *, for_change: bool = False
) -> TaskAccess:
    """Load a task the user may see. for_change also requires a project that is not archived."""
    task = await session.get(Task, task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    project, can_manage = await get_project_access(
        session, user, task.project_id, lock="shared" if for_change else None, resource="Task"
    )
    if for_change:
        ensure_not_archived(project)
    return TaskAccess(task, project, can_manage)


async def create_task(
    session: AsyncSession, cache: TaskCountCache, user: User, project_id: int, data: TaskCreate
) -> Task:
    project, can_manage = await get_project_access(session, user, project_id, lock="shared")
    ensure_not_archived(project)
    if not can_manage:
        check_member_assignment(user, data.assignee_id)
    if data.assignee_id is not None:
        await lock_assignee(session, project.team_id, data.assignee_id)

    task = Task(project_id=project_id, created_by=user.id, **data.model_dump())
    session.add(task)
    await session.commit()
    await cache.invalidate(project_id)
    return task


async def list_tasks(
    session: AsyncSession, user: User, project_id: int, params: TaskQuery
) -> Page[TaskRead]:
    await get_project_access(session, user, project_id)
    query = select(Task).where(Task.project_id == project_id, *task_filters(params))
    rows, next_cursor = await paginate(
        session, query, task_sort(params.sort), params.cursor, params.limit
    )
    return Page(items=[TaskRead.model_validate(row.Task) for row in rows], next_cursor=next_cursor)


def task_filters(params: TaskQuery) -> list[ColumnElement[bool]]:
    filters: list[ColumnElement[bool]] = []
    if params.status is not None:
        filters.append(Task.status == params.status)
    if params.priority is not None:
        filters.append(Task.priority == params.priority)
    if params.assignee_id is not None:
        filters.append(Task.assignee_id == params.assignee_id)
    if params.unassigned:
        filters.append(Task.assignee_id.is_(None))
    if params.due_from is not None:
        filters.append(Task.due_date >= params.due_from)
    if params.due_to is not None:
        filters.append(Task.due_date <= params.due_to)
    if params.search is not None:
        # autoescape makes % and _ ordinary characters instead of wildcards.
        filters.append(Task.title.icontains(params.search, autoescape=True))
    return filters


def task_sort(sort: TaskSort) -> Sort:
    field, descending = sort.removeprefix("-"), sort.startswith("-")
    if field == "priority":
        # As text, priorities would sort alphabetically: high, low, medium.
        ranks = {TaskPriority.LOW: 1, TaskPriority.MEDIUM: 2, TaskPriority.HIGH: 3}
        column = case(ranks, value=Task.priority)
    elif field == "due_date":
        # NULL cannot be compared. The stand-in puts undated tasks last in both directions.
        # It is written into the SQL exactly as in the index, or PostgreSQL would not use the index.
        stand_in = "'-infinity'::date" if descending else "'infinity'::date"
        column = func.coalesce(Task.due_date, literal_column(stand_in, Date))
    else:
        column = Task.created_at
    return Sort(sort, (column, Task.id), descending)


async def get_task(session: AsyncSession, user: User, task_id: int) -> Task:
    return (await get_task_access(session, user, task_id)).task


async def update_task(
    session: AsyncSession, cache: TaskCountCache, user: User, task_id: int, data: TaskUpdate
) -> Task:
    task, project, can_manage = await get_task_access(session, user, task_id, for_change=True)
    # Ignore values that are already set, so clients may send a whole task back.
    changes = {
        field: value
        for field, value in data.model_dump(exclude_unset=True).items()
        if getattr(task, field) != value
    }
    if not can_manage:
        check_member_changes(user, task, changes)
    if changes.get("assignee_id") is not None:
        await lock_assignee(session, project.team_id, changes["assignee_id"])

    for field, value in changes.items():
        setattr(task, field, value)
    try:
        await session.commit()
    except StaleDataError:
        # Another request deleted the task after it was loaded above.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found") from None
    if "status" in changes:
        await cache.invalidate(project.id)
    return task


async def delete_task(
    session: AsyncSession, cache: TaskCountCache, user: User, task_id: int
) -> None:
    task, project, can_manage = await get_task_access(session, user, task_id, for_change=True)
    if not can_manage and task.created_by != user.id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Only its creator or a team manager can delete this task"
        )
    await session.execute(delete(Task).where(Task.id == task_id))
    await session.commit()
    await cache.invalidate(project.id)


def check_member_changes(user: User, task: Task, changes: dict[str, Any]) -> None:
    """Members edit tasks they created. On other tasks, an assignee may change only the status."""
    if task.created_by == user.id:
        check_member_assignment(user, changes.get("assignee_id"))
    elif task.assignee_id != user.id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "You can only change tasks you created or are assigned"
        )
    elif changes.keys() - {"status"}:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "You can only change the status of a task assigned to you"
        )


def check_member_assignment(user: User, assignee_id: int | None) -> None:
    if assignee_id not in (None, user.id):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Only a team manager can assign tasks to other people"
        )


async def lock_assignee(session: AsyncSession, team_id: int, assignee_id: int) -> None:
    """Require an active team member, and keep them in the team until this change is committed."""
    member = await session.scalar(
        select(TeamMembership.user_id)
        .join(User, User.id == TeamMembership.user_id)
        .where(
            TeamMembership.team_id == team_id,
            TeamMembership.user_id == assignee_id,
            User.is_active.is_(True),
        )
        .with_for_update(read=True, of=TeamMembership)
    )
    if member is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Assignee must be an active member of the team"
        )


async def add_comment(
    session: AsyncSession, user: User, task_id: int, data: CommentCreate
) -> CommentRead:
    await get_task_access(session, user, task_id, for_change=True)
    comment = Comment(task_id=task_id, author_id=user.id, body=data.body)
    session.add(comment)
    try:
        await session.commit()
    except IntegrityError as error:
        if "fk_comments_task_id_tasks" not in str(error.orig):
            raise
        # Another request deleted the task after it was loaded above.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found") from None
    return to_comment(comment, user.full_name)


async def list_comments(
    session: AsyncSession, user: User, task_id: int, cursor: str | None, limit: int
) -> Page[CommentRead]:
    await get_task_access(session, user, task_id)
    query = (
        select(Comment, User.full_name)
        .join(User, User.id == Comment.author_id)
        .where(Comment.task_id == task_id)
    )
    rows, next_cursor = await paginate(session, query, Sort("id", (Comment.id,)), cursor, limit)
    return Page(
        items=[to_comment(row.Comment, row.full_name) for row in rows], next_cursor=next_cursor
    )


def to_comment(comment: Comment, author_name: str) -> CommentRead:
    return CommentRead(
        id=comment.id,
        task_id=comment.task_id,
        author_id=comment.author_id,
        author_name=author_name,
        body=comment.body,
        created_at=comment.created_at,
    )
