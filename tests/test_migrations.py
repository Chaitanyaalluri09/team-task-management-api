import asyncio

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, pool
from sqlalchemy.ext.asyncio import create_async_engine


def get_tables(url: str) -> set[str]:
    async def read() -> set[str]:
        engine = create_async_engine(url, poolclass=pool.NullPool)
        async with engine.connect() as connection:
            names = await connection.run_sync(lambda sync: inspect(sync).get_table_names())
        await engine.dispose()
        return set(names)

    return asyncio.run(read())


def test_migrations_roll_back_and_reapply(
    migrated_database_url: str, alembic_config: Config
) -> None:
    assert {"users", "refresh_tokens", "teams", "team_memberships"} <= get_tables(
        migrated_database_url
    )

    command.downgrade(alembic_config, "base")
    assert get_tables(migrated_database_url) == {"alembic_version"}

    command.upgrade(alembic_config, "head")
    assert {"users", "refresh_tokens", "teams", "team_memberships"} <= get_tables(
        migrated_database_url
    )


def test_models_match_migrations(migrated_database_url: str, alembic_config: Config) -> None:
    """Raise if a model changed without a migration. Check constraints are not compared."""
    command.check(alembic_config)
