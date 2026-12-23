from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.auth.service import unauthorized
from app.core.config import SettingsDep
from app.core.database import SessionDep
from app.core.security import read_access_token
from app.users.models import User

# auto_error is off so that every failure below gives the same 401 response.
bearer = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    session: SessionDep,
    settings: SettingsDep,
) -> User:
    """Identify the caller. The user is loaded every time, so deactivation works immediately."""
    user_id = read_access_token(credentials.credentials, settings) if credentials else None
    user = await session.get(User, user_id) if user_id is not None else None
    if user is None or not user.is_active:
        raise unauthorized("Not authenticated")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def require_admin(user: CurrentUser) -> User:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin access required")
    return user


AdminUser = Annotated[User, Depends(require_admin)]
