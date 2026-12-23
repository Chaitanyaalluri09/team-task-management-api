"""Send conflicting requests at the same time over HTTP and check that no rule is broken.

Usage: python -m scripts.race

It starts its own API server on a temporary database, taskapp_race, and deletes that database at the
end. PostgreSQL must be running. Redis is not used.
"""

import asyncio
import multiprocessing
import sys
import time
from collections import Counter
from uuid import uuid4

import httpx2
import uvicorn
from alembic import command
from alembic.config import Config
from sqlalchemy import make_url, pool, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.auth.service import add_token_pair
from app.core.config import Settings, get_settings
from app.core.security import create_access_token
from app.main import create_app
from scripts.seed import ALEMBIC_INI, autocommit_engine

DATABASE = "taskapp_race"
PORT = 8125

REFRESH_ROUNDS, REFRESH_REQUESTS = 50, 20
DEMOTION_ROUNDS = 100
REMOVAL_ROUNDS, ASSIGNMENTS = 100, 10

# Users 1 and 2 manage team 1, where user 3 is removed. Users 4 and 5 demote each other in team 2.
# User 6 only refreshes tokens. The races share no rows, so they can run together.
SETUP_SQL = [
    """
    INSERT INTO users (id, email, password_hash, full_name) OVERRIDING SYSTEM VALUE
    SELECT n, 'user' || n || '@example.com', 'no-login', 'User ' || n FROM generate_series(1, 6) n
    """,
    "INSERT INTO teams (id, name, created_by) OVERRIDING SYSTEM VALUE "
    "VALUES (1, 'Removal', 1), (2, 'Demotion', 4)",
    "INSERT INTO team_memberships (team_id, user_id, role) VALUES "
    "(1, 1, 'manager'), (1, 2, 'manager'), (2, 4, 'manager'), (2, 5, 'manager')",
    "INSERT INTO projects (id, team_id, name) OVERRIDING SYSTEM VALUE VALUES (1, 1, 'Race')",
    f"""
    INSERT INTO tasks (id, project_id, title, created_by) OVERRIDING SYSTEM VALUE
    SELECT n, 1, 'Task ' || n, 1 FROM generate_series(1, {ASSIGNMENTS}) n
    """,
]


def race_database_url() -> str:
    url = make_url(str(get_settings().database_url))
    return url.set(database=DATABASE).render_as_string(hide_password=False)


async def replace_database(*, create: bool) -> None:
    engine = autocommit_engine(str(get_settings().database_url))
    async with engine.connect() as connection:
        await connection.execute(text(f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)"))
        if create:
            await connection.execute(text(f"CREATE DATABASE {DATABASE}"))
    await engine.dispose()


def run_server() -> None:
    settings = Settings(database_url=race_database_url(), redis_url=None)
    uvicorn.run(create_app(settings), port=PORT, log_level="critical")


def wait_until_ready() -> None:
    for _ in range(100):
        try:
            httpx2.get(f"http://127.0.0.1:{PORT}/health")
            return
        except httpx2.TransportError:
            time.sleep(0.1)
    raise RuntimeError("The API did not start")


def as_user(user_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id, get_settings())}"}


async def race_refresh(client: httpx2.AsyncClient, engine: AsyncEngine) -> bool:
    """One refresh token sent many times at once works once, and the reuse ends the session."""
    sessions = async_sessionmaker(engine)
    codes: Counter[int] = Counter()
    violations = 0
    for _ in range(REFRESH_ROUNDS):
        async with sessions() as session:
            token = add_token_pair(session, 6, uuid4(), get_settings()).refresh_token
            await session.commit()
        responses = await asyncio.gather(
            *(
                client.post("/auth/refresh", json={"refresh_token": token})
                for _ in range(REFRESH_REQUESTS)
            )
        )
        round_codes = Counter(response.status_code for response in responses)
        violations += round_codes != {200: 1, 401: REFRESH_REQUESTS - 1}
        codes += round_codes
    async with engine.connect() as connection:
        active = await connection.scalar(
            text("SELECT count(*) FROM refresh_tokens WHERE revoked_at IS NULL")
        )
    return report("Token refresh", REFRESH_ROUNDS, codes, violations + active)


async def race_demotion(client: httpx2.AsyncClient, engine: AsyncEngine) -> bool:
    """Two managers who demote each other leave exactly one manager."""
    codes: Counter[int] = Counter()
    violations = 0
    for _ in range(DEMOTION_ROUNDS):
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE team_memberships SET role = 'manager' WHERE team_id = 2")
            )
        responses = await asyncio.gather(
            *(
                client.patch(
                    f"/teams/2/members/{target}", json={"role": "member"}, headers=as_user(user)
                )
                for user, target in ((4, 5), (5, 4))
            )
        )
        codes.update(response.status_code for response in responses)
        async with engine.connect() as connection:
            managers = await connection.scalar(
                text("SELECT count(*) FROM team_memberships WHERE team_id = 2 AND role = 'manager'")
            )
        violations += managers != 1
    return report("Mutual demotion", DEMOTION_ROUNDS, codes, violations)


async def race_removal(client: httpx2.AsyncClient, engine: AsyncEngine) -> bool:
    """A member who is removed while tasks are assigned to them keeps none of the tasks."""
    codes: Counter[int] = Counter()
    violations = 0
    for number in range(REMOVAL_ROUNDS):
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO team_memberships (team_id, user_id, role) VALUES (1, 3, 'member')"
                )
            )
        requests = [
            client.patch(f"/tasks/{task_id}", json={"assignee_id": 3}, headers=as_user(1))
            for task_id in range(1, ASSIGNMENTS + 1)
        ]
        # The removal is sent at a different position each time.
        position = number % (ASSIGNMENTS + 1)
        requests.insert(position, client.delete("/teams/1/members/3", headers=as_user(2)))
        responses = await asyncio.gather(*requests)
        codes.update(response.status_code for response in responses)
        # Without this check, a removal that fails would look like a success.
        violations += responses[position].status_code != 204
        async with engine.connect() as connection:
            violations += await connection.scalar(
                text("SELECT count(*) FROM tasks WHERE assignee_id = 3")
            )
    return report("Assign while removing", REMOVAL_ROUNDS, codes, violations)


def report(name: str, rounds: int, codes: Counter[int], violations: int) -> bool:
    errors = sum(count for code, count in codes.items() if code >= 500)
    print(
        f"{name}: {rounds} rounds, {codes.total()} requests, {violations} violations, "
        f"{errors} server errors, status codes {dict(sorted(codes.items()))}"
    )
    return violations == 0 and errors == 0


async def run_races() -> bool:
    engine = create_async_engine(race_database_url(), poolclass=pool.NullPool)
    async with engine.begin() as connection:
        for statement in SETUP_SQL:
            await connection.execute(text(statement))
    async with httpx2.AsyncClient(base_url=f"http://127.0.0.1:{PORT}/api/v1", timeout=30) as client:
        results = await asyncio.gather(
            race_refresh(client, engine),
            race_demotion(client, engine),
            race_removal(client, engine),
        )
    await engine.dispose()
    return all(results)


def main() -> None:
    asyncio.run(replace_database(create=True))
    server = multiprocessing.Process(target=run_server, daemon=True)
    try:
        config = Config(ALEMBIC_INI)
        config.attributes["database_url"] = race_database_url()
        command.upgrade(config, "head")
        server.start()
        wait_until_ready()
        passed = asyncio.run(run_races())
    finally:
        if server.pid is not None:
            server.terminate()
            server.join()
        asyncio.run(replace_database(create=False))
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
