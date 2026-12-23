from collections.abc import Sequence

from fastapi import APIRouter

from app.auth.dependencies import AdminUser, CurrentUser
from app.core.database import SessionDep
from app.core.fields import Limit, Offset, ResourceId
from app.users import service
from app.users.models import User
from app.users.schemas import UserRead, UserUpdate

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me", response_model=UserRead)
async def read_current_user(user: CurrentUser) -> User:
    return user


@router.get("", response_model=list[UserRead])
async def list_users(
    admin: AdminUser, session: SessionDep, limit: Limit = 50, offset: Offset = 0
) -> Sequence[User]:
    return await service.list_users(session, limit, offset)


@router.patch("/{user_id}", response_model=UserRead)
async def update_user(
    user_id: ResourceId, data: UserUpdate, admin: AdminUser, session: SessionDep
) -> User:
    return await service.update_user(session, admin, user_id, data)
