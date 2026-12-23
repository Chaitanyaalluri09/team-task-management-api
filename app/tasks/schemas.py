from datetime import date, datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.fields import Description, Name
from app.core.pagination import Cursor
from app.tasks.models import TaskPriority, TaskStatus

Title = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\x00]+$"),
]
UserId = Annotated[int, Field(ge=1, le=2**31 - 1)]


class TaskCreate(BaseModel):
    title: Title
    description: Description | None = None
    priority: TaskPriority = TaskPriority.MEDIUM
    due_date: date | None = None
    assignee_id: UserId | None = None


class TaskUpdate(BaseModel):
    """Only the fields that were sent are changed. Fields without "| None" cannot be null."""

    title: Title = None
    description: Description | None = None
    status: TaskStatus = None
    priority: TaskPriority = None
    due_date: date | None = None
    assignee_id: UserId | None = None


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    title: str
    description: str | None
    status: TaskStatus
    priority: TaskPriority
    due_date: date | None
    created_by: int
    assignee_id: int | None
    created_at: datetime
    updated_at: datetime


class TaskSort(StrEnum):
    """A minus sign means descending."""

    CREATED_AT = "created_at"
    CREATED_AT_DESC = "-created_at"
    DUE_DATE = "due_date"
    DUE_DATE_DESC = "-due_date"
    PRIORITY = "priority"
    PRIORITY_DESC = "-priority"


class TaskQuery(BaseModel):
    """Query parameters of the task list. Unknown ones are rejected, so a typo in a filter
    cannot silently return the wrong tasks."""

    model_config = ConfigDict(extra="forbid")

    status: TaskStatus | None = None
    priority: TaskPriority | None = None
    assignee_id: UserId | None = None
    unassigned: bool = False
    due_from: date | None = None
    due_to: date | None = None
    search: Name | None = Field(default=None, description="Text to find in the title")
    sort: TaskSort = TaskSort.CREATED_AT
    cursor: Cursor | None = None
    limit: int = Field(default=50, ge=1, le=100)


class CommentCreate(BaseModel):
    body: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=2000, pattern=r"^[^\x00]+$"
        ),
    ]


class CommentRead(BaseModel):
    id: int
    task_id: int
    author_id: int
    author_name: str
    body: str
    created_at: datetime
