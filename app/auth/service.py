import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import RefreshToken
from app.auth.schemas import LoginRequest, RegisterRequest, TokenPair
from app.core.config import Settings
from app.core.security import (
    create_access_token,
    create_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.users.models import User

logger = logging.getLogger(__name__)


def unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED, detail, headers={"WWW-Authenticate": "Bearer"}
    )


async def register(session: AsyncSession, data: RegisterRequest) -> User:
    user = User(
        email=data.email,
        password_hash=await hash_password(data.password.get_secret_value()),
        full_name=data.full_name,
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError as error:
        # Let the constraint decide: checking first would miss simultaneous registrations.
        if "uq_users_email" not in str(error.orig):
            raise
        raise HTTPException(status.HTTP_409_CONFLICT, "Email is already registered") from None
    return user


async def login(session: AsyncSession, data: LoginRequest, settings: Settings) -> TokenPair:
    user = await session.scalar(select(User).where(User.email == data.email))
    password_is_correct = await verify_password(
        data.password.get_secret_value(), user.password_hash if user else None
    )
    # One message for every failure, so it does not reveal which emails exist.
    if user is None or not password_is_correct or not user.is_active:
        raise unauthorized("Incorrect email or password")

    tokens = add_token_pair(session, user.id, uuid4(), settings)
    await session.commit()
    return tokens


async def refresh(session: AsyncSession, raw_token: str, settings: Settings) -> TokenPair:
    """Exchange a refresh token for a new pair. Using a revoked token revokes its family."""
    invalid = unauthorized("Invalid refresh token")
    token_hash = hash_refresh_token(raw_token)
    user = await lock_token_owner(session, token_hash)
    if user is None:
        raise invalid

    # Read only after taking the lock, to see what a simultaneous request committed.
    token = await session.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
    if token is None:
        raise invalid
    now = datetime.now(UTC)
    if token.revoked_at is not None:
        await revoke_family(session, token.family_id)
        # Commit before raising, otherwise closing the session would undo the revocation.
        await session.commit()
        logger.warning("Revoked refresh token used again by user %s", user.id)
        raise invalid
    if token.expires_at <= now or not user.is_active:
        raise invalid

    token.revoked_at = now
    tokens = add_token_pair(session, user.id, token.family_id, settings)
    await session.commit()
    return tokens


async def logout(session: AsyncSession, raw_token: str) -> None:
    """Revoke the token's family. An unknown token is ignored: there is nothing to end."""
    token_hash = hash_refresh_token(raw_token)
    if await lock_token_owner(session, token_hash) is None:
        return
    family_id = await session.scalar(
        select(RefreshToken.family_id).where(RefreshToken.token_hash == token_hash)
    )
    if family_id is not None:
        await revoke_family(session, family_id)
    await session.commit()


async def lock_token_owner(session: AsyncSession, token_hash: str) -> User | None:
    """Lock the user's row, so refreshes and logouts for one user run one after another.

    Locking only the token would let a revocation miss a token that another request is issuing.
    """
    return await session.scalar(
        select(User)
        .join(RefreshToken, RefreshToken.user_id == User.id)
        .where(RefreshToken.token_hash == token_hash)
        .with_for_update(of=User)
    )


async def revoke_family(session: AsyncSession, family_id: UUID) -> None:
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )


async def revoke_user_tokens(session: AsyncSession, user_id: int) -> None:
    """End every session of one user. The caller commits."""
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )


def add_token_pair(
    session: AsyncSession, user_id: int, family_id: UUID, settings: Settings
) -> TokenPair:
    """Create both tokens and add the refresh token's hash to the session. The caller commits."""
    refresh_token = create_refresh_token()
    session.add(
        RefreshToken(
            user_id=user_id,
            token_hash=hash_refresh_token(refresh_token),
            family_id=family_id,
            expires_at=datetime.now(UTC) + timedelta(days=settings.refresh_token_days),
        )
    )
    return TokenPair(
        access_token=create_access_token(user_id, settings), refresh_token=refresh_token
    )
