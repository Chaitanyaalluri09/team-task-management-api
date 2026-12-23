from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.core.fields import Email, Name
from app.teams.models import TeamRole


class TeamCreate(BaseModel):
    name: Name


class TeamRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    created_by: int
    created_at: datetime


class MemberAdd(BaseModel):
    email: Email
    role: TeamRole = TeamRole.MEMBER


class MemberUpdate(BaseModel):
    role: TeamRole


class MemberRead(BaseModel):
    user_id: int
    email: str
    full_name: str
    is_active: bool
    role: TeamRole


class TeamDetail(TeamRead):
    members: list[MemberRead]
