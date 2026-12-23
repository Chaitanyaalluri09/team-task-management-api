from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import MetaData
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

# Predictable names, so migrations can refer to a constraint when changing or dropping it.
NAMING_CONVENTION = {
    "pk": "pk_%(table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "ix": "ix_%(table_name)s_%(column_0_name)s",
}


class Base(DeclarativeBase):
    """Parent of every model. Its metadata describes the whole schema."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    # Fetch database-generated values such as updated_at during INSERT and UPDATE.
    # Loading them later, on attribute access, fails in async code.
    __mapper_args__ = {"eager_defaults": True}


def create_engine(database_url: str) -> AsyncEngine:
    """Create the engine, which owns the connection pool. It connects on first use."""
    # pool_pre_ping replaces dead connections, for example after a database restart.
    return create_async_engine(database_url, pool_pre_ping=True)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create the factory that produces one session per request."""
    # Objects stay readable after commit instead of triggering a hidden query.
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Provide a session for one request. Services commit; uncommitted work is rolled back."""
    async with request.app.state.session_factory() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]
