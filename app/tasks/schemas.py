from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.fields import Description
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
