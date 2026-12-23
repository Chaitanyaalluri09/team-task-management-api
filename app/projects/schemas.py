from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.core.fields import Description, Name


class ProjectCreate(BaseModel):
    name: Name
    description: Description | None = None


class ProjectUpdate(BaseModel):
    """Only the fields that were sent are changed. A None default without "| None" in the type
    means the field can be left out but cannot be null."""

    name: Name = None
    description: Description | None = None
    archived: bool = None


class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    team_id: int
    name: str
    description: str | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


class TaskCounts(BaseModel):
    todo: int = 0
    in_progress: int = 0
    done: int = 0


class ProjectDetail(ProjectRead):
    task_counts: TaskCounts
