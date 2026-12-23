from fastapi import APIRouter, status

from app.auth import service
from app.auth.schemas import LoginRequest, RefreshTokenRequest, RegisterRequest, TokenPair
from app.core.config import SettingsDep
from app.core.database import SessionDep
from app.users.models import User
from app.users.schemas import UserRead

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", status_code=status.HTTP_201_CREATED, response_model=UserRead)
async def register(data: RegisterRequest, session: SessionDep) -> User:
    return await service.register(session, data)


@router.post("/login")
async def login(data: LoginRequest, session: SessionDep, settings: SettingsDep) -> TokenPair:
    return await service.login(session, data, settings)


@router.post("/refresh")
async def refresh(
    data: RefreshTokenRequest, session: SessionDep, settings: SettingsDep
) -> TokenPair:
    return await service.refresh(session, data.refresh_token, settings)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(data: RefreshTokenRequest, session: SessionDep) -> None:
    await service.logout(session, data.refresh_token)
