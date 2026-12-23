from datetime import datetime

from pydantic import BaseModel, ConfigDict


class UserRead(BaseModel):
    """What the API returns about a user. It has no password_hash field, so none can leak."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    is_admin: bool
    is_active: bool
    created_at: datetime


class UserUpdate(BaseModel):
    is_admin: bool | None = None
    is_active: bool | None = None
