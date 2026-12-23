"""Rebuild the taskapp_perf database with 100,000 repeatable tasks.

Usage: python -m scripts.seed

It deletes and recreates taskapp_perf, on the server from DATABASE_URL, and touches nothing else.
"""

import asyncio
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import make_url, pool, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import get_settings

PERF_DATABASE = "taskapp_perf"
ALEMBIC_INI = Path(__file__).parent.parent / "alembic.ini"

USERS, TEAMS, PROJECTS, TASKS = 1_000, 50, 500, 100_000

# Each team has 20 members and 10 projects. Projects 1 and 2 hold 20% and 10% of all tasks, and the
# rest are shared evenly, because real projects are rarely the same size. IDs follow creation time.
SEED_SQL = [
    # Makes every random() below return the same values on every run.
    "SELECT setseed(0.42)",
    f"""
    INSERT INTO users (id, email, password_hash, full_name)
    SELECT n, 'user' || n || '@example.com', 'no-login', 'User ' || n
    FROM generate_series(1, {USERS}) AS n
    """,
    f"""
    INSERT INTO teams (id, name, created_by)
    SELECT n, 'Team ' || n, (n - 1) * 20 + 1 FROM generate_series(1, {TEAMS}) AS n
    """,
    f"""
    INSERT INTO team_memberships (team_id, user_id, role)
    SELECT (n - 1) / 20 + 1, n, CASE WHEN n % 20 = 1 THEN 'manager' ELSE 'member' END
    FROM generate_series(1, {USERS}) AS n
    """,
    f"""
    INSERT INTO projects (id, team_id, name)
    SELECT n, (n - 1) % {TEAMS} + 1, 'Project ' || n FROM generate_series(1, {PROJECTS}) AS n
    """,
    f"""
    INSERT INTO tasks (id, project_id, title, status, priority, due_date, created_by, assignee_id,
                       created_at, updated_at)
    SELECT n, project_id,
        (ARRAY['Fix', 'Update', 'Review', 'Test', 'Document', 'Plan', 'Remove', 'Check'])
            [1 + floor(r1 * 8)::int] || ' ' ||
        (ARRAY['login', 'backup', 'invoice', 'printer', 'network', 'report', 'server', 'laptop',
               'email', 'password', 'monitor', 'license', 'router', 'website', 'database', 'phone',
               'calendar', 'firewall', 'storage', 'account'])[1 + floor(r2 * 20)::int]
            || ' ' || n,
        CASE WHEN r3 < 0.60 THEN 'done' WHEN r3 < 0.85 THEN 'todo' ELSE 'in_progress' END,
        CASE WHEN r4 < 0.20 THEN 'high' WHEN r4 < 0.80 THEN 'medium' ELSE 'low' END,
        CASE WHEN r5 < 0.70 THEN created_at::date + floor(r6 * 60)::int END,
        team * 20 + 1,
        CASE WHEN r7 < 0.80 THEN team * 20 + 1 + floor(r8 * 20)::int END,
        created_at, created_at
    FROM (
        SELECT *, (project_id - 1) % {TEAMS} AS team,
            timestamptz '2025-01-01 00:00+00' + n * interval '10 minutes' AS created_at
        FROM (
            SELECT n,
                CASE WHEN r0 < 0.20 THEN 1 WHEN r0 < 0.30 THEN 2
                     ELSE 3 + floor((r0 - 0.30) / 0.70 * {PROJECTS - 2})::int END AS project_id,
                random() AS r1, random() AS r2, random() AS r3, random() AS r4,
                random() AS r5, random() AS r6, random() AS r7, random() AS r8
            FROM (SELECT n, random() AS r0 FROM generate_series(1, {TASKS}) AS n) AS numbers
        ) AS chosen
    ) AS dated
    ORDER BY n
    """,
    *(
        f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), max(id)) FROM {table}"
        for table in ("users", "teams", "projects", "tasks")
    ),
]


def perf_database_url() -> str:
    url = make_url(str(get_settings().database_url))
    return url.set(database=PERF_DATABASE).render_as_string(hide_password=False)


def autocommit_engine(url: str) -> AsyncEngine:
    """For CREATE DATABASE and VACUUM, which cannot run inside a transaction."""
    return create_async_engine(url, isolation_level="AUTOCOMMIT", poolclass=pool.NullPool)


async def recreate_database() -> None:
    engine = autocommit_engine(str(get_settings().database_url))
    async with engine.connect() as connection:
        await connection.execute(text(f"DROP DATABASE IF EXISTS {PERF_DATABASE} WITH (FORCE)"))
        await connection.execute(text(f"CREATE DATABASE {PERF_DATABASE}"))
    await engine.dispose()


async def insert_data() -> None:
    engine = create_async_engine(perf_database_url(), poolclass=pool.NullPool)
    async with engine.begin() as connection:
        for statement in SEED_SQL:
            await connection.execute(text(statement))
    await engine.dispose()

    engine = autocommit_engine(perf_database_url())
    async with engine.connect() as connection:
        # Gives the planner statistics about the new data.
        await connection.execute(text("VACUUM ANALYZE"))
        largest = await connection.execute(
            text("SELECT project_id, count(*) FROM tasks GROUP BY 1 ORDER BY 2 DESC LIMIT 3")
        )
        total = await connection.scalar(text("SELECT count(*) FROM tasks"))
        print(f"{total} tasks. Largest projects (id, tasks): {[tuple(row) for row in largest]}")
    await engine.dispose()


def main() -> None:
    asyncio.run(recreate_database())
    config = Config(ALEMBIC_INI)
    config.attributes["database_url"] = perf_database_url()
    command.upgrade(config, "head")
    asyncio.run(insert_data())


if __name__ == "__main__":
    main()
