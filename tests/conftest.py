import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from httpx2 import ASGITransport, AsyncClient
from sqlalchemy import make_url, pool, text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import Settings, get_settings
from app.main import create_app

TEST_DATABASE = "taskapp_test"
ALEMBIC_INI = Path(__file__).parent.parent / "alembic.ini"


async def recreate_test_database(admin_url: str) -> None:
    # CREATE and DROP DATABASE cannot run inside a transaction.
    engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT", poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.execute(text(f"DROP DATABASE IF EXISTS {TEST_DATABASE} WITH (FORCE)"))
        await connection.execute(text(f"CREATE DATABASE {TEST_DATABASE}"))
    await engine.dispose()


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    """Run async tests on asyncio only; asyncpg does not support trio."""
    return "asyncio"


@pytest.fixture(scope="session")
def database_url() -> str:
    """Create an empty test database on the configured server and return its URL."""
    url = make_url(str(get_settings().database_url))
    asyncio.run(recreate_test_database(url.render_as_string(hide_password=False)))
    return url.set(database=TEST_DATABASE).render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def alembic_config(database_url: str) -> Config:
    config = Config(ALEMBIC_INI)
    config.attributes["database_url"] = database_url
    return config


@pytest.fixture(scope="session")
def migrated_database_url(database_url: str, alembic_config: Config) -> str:
    """Build the test schema with the real migrations."""
    command.upgrade(alembic_config, "head")
    return database_url


@pytest.fixture
def settings(migrated_database_url: str) -> Settings:
    return Settings(
        _env_file=None, database_url=migrated_database_url, jwt_secret_key="test-secret-" * 4
    )


@pytest.fixture
async def connection(migrated_database_url: str) -> AsyncIterator[AsyncConnection]:
    """Provide a connection whose work is undone after the test, even if the test commits."""
    engine = create_async_engine(migrated_database_url, poolclass=pool.NullPool)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        yield connection
        await transaction.rollback()
    await engine.dispose()


@pytest.fixture
def session_factory(connection: AsyncConnection) -> async_sessionmaker[AsyncSession]:
    """Create sessions that share the connection, so tests see what the API committed."""
    # With create_savepoint, commit() ends a savepoint and not the outer transaction.
    return async_sessionmaker(
        connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
    )


@pytest.fixture
async def session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session


@pytest.fixture
async def client(
    settings: Settings, session_factory: async_sessionmaker[AsyncSession]
) -> AsyncIterator[AsyncClient]:
    """Call the API in-process. Every request gets its own session, as in production."""
    app = create_app(settings)
    # ASGITransport does not run the lifespan, so the session factory is set here.
    app.state.session_factory = session_factory
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test/api/v1") as client:
        yield client
