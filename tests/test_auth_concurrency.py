"""Simultaneous requests need separate connections, so these tests commit and then clean up."""

import asyncio
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth import service
from app.auth.models import RefreshToken
from app.core.config import Settings
from app.core.database import create_engine, create_session_factory
from app.users.models import User

pytestmark = pytest.mark.anyio

ROUNDS = 10


@pytest.fixture
async def real_sessions(settings: Settings) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_engine(str(settings.database_url))
    factory = create_session_factory(engine)
    try:
        yield factory
    finally:
        async with factory() as session:
            await session.execute(delete(User))
            await session.commit()
        await engine.dispose()


async def start_family(factory: async_sessionmaker[AsyncSession], settings: Settings) -> str:
    async with factory() as session:
        user = User(email=f"{uuid4().hex}@example.com", password_hash="x", full_name="A")
        session.add(user)
        await session.flush()
        tokens = service.add_token_pair(session, user.id, uuid4(), settings)
        await session.commit()
        return tokens.refresh_token


async def try_refresh(
    factory: async_sessionmaker[AsyncSession], token: str, settings: Settings
) -> str | None:
    async with factory() as session:
        try:
            return (await service.refresh(session, token, settings)).refresh_token
        except HTTPException:
            return None


async def count_active(factory: async_sessionmaker[AsyncSession]) -> int:
    async with factory() as session:
        return await session.scalar(
            select(func.count()).select_from(RefreshToken).where(RefreshToken.revoked_at.is_(None))
        )


async def test_token_used_twice_at_once_succeeds_once(
    real_sessions: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    for _ in range(ROUNDS):
        token = await start_family(real_sessions, settings)

        results = await asyncio.gather(
            *(try_refresh(real_sessions, token, settings) for _ in range(2))
        )

        assert results.count(None) == 1


async def test_reuse_during_a_refresh_leaves_no_valid_token(
    real_sessions: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    for _ in range(ROUNDS):
        old = await start_family(real_sessions, settings)
        current = await try_refresh(real_sessions, old, settings)

        await asyncio.gather(
            try_refresh(real_sessions, current, settings),
            try_refresh(real_sessions, old, settings),
        )

        assert await count_active(real_sessions) == 0
