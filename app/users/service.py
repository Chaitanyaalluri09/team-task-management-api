from collections.abc import Sequence

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.service import revoke_user_tokens
from app.users.models import User
from app.users.schemas import UserUpdate


async def list_users(session: AsyncSession, limit: int, offset: int) -> Sequence[User]:
    return (await session.scalars(select(User).order_by(User.id).limit(limit).offset(offset))).all()


async def update_user(session: AsyncSession, admin: User, user_id: int, data: UserUpdate) -> User:
    """Change a user's admin or active status. Fields left out of the request stay the same."""
    if user_id == admin.id:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "You cannot change your own admin or active status"
        )
    # Token refresh locks the same row, so it cannot issue a token while we revoke them all.
    user = await session.get(User, user_id, with_for_update=True)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")

    if data.is_admin is not None:
        user.is_admin = data.is_admin
    if data.is_active is not None:
        user.is_active = data.is_active
    if not user.is_active:
        # Otherwise old sessions would work again if the account is reactivated.
        await revoke_user_tokens(session, user.id)
    await session.commit()
    return user
