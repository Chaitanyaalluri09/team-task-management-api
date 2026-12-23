"""Measure the API's real queries on taskapp_perf, with different indexes on tasks.

Usage: python -m scripts.seed, then python -m scripts.measure

It captures the SQL that the services send, runs it with EXPLAIN (ANALYZE, BUFFERS) and prints
Markdown tables. Each configuration starts from the "before" indexes and adds one candidate.
"""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from statistics import median
from typing import Any

from sqlalchemy import event, pool, select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, create_async_engine

from app.core.cache import TaskCountCache
from app.core.pagination import encode_cursor
from app.projects.service import get_project_detail
from app.tasks.models import Task
from app.tasks.schemas import TaskQuery
from app.tasks.service import list_tasks, task_sort
from app.teams.service import remove_member
from app.users.models import User
from scripts.seed import autocommit_engine, perf_database_url

RUNS = 7
LARGE, TYPICAL = 1, 100  # project IDs with about 20,000 and 140 tasks
DEEP = 15_000  # rows before the deep page
ADMIN = User(id=1, is_admin=True)

BEFORE = ["CREATE INDEX ix_tasks_project_id ON tasks (project_id)"]
CREATED = "CREATE INDEX ix_created ON tasks (project_id, created_at, id)"
# asyncpg sends date.max as infinity. An index is used only if its expression is the same.
DUE = "CREATE INDEX ix_due ON tasks (project_id, coalesce(due_date, date 'infinity'), id)"
ASSIGNEE = "CREATE INDEX ix_assignee ON tasks (assignee_id)"
PROJECT_ASSIGNEE = "CREATE INDEX ix_project_assignee ON tasks (project_id, assignee_id)"
TITLE = "CREATE INDEX ix_title ON tasks USING gin (title gin_trgm_ops)"
CONFIGURATIONS: dict[str, list[str]] = {
    "before": BEFORE,
    "created_at": [CREATED],
    "due_date": [*BEFORE, DUE],
    "assignee": [*BEFORE, ASSIGNEE],
    "project and assignee": [*BEFORE, PROJECT_ASSIGNEE],
    "title": [*BEFORE, TITLE],
    "after": [CREATED, DUE, PROJECT_ASSIGNEE],
}

Statement = tuple[str, Any]
Case = Callable[[AsyncSession], Awaitable[Any]]


@dataclass
class Result:
    milliseconds: float
    pages: int
    rows: int
    plan: str


def task_list(project_id: int, *, deep: bool = False, **params: Any) -> Case:
    async def run(session: AsyncSession) -> None:
        query = TaskQuery(**params)
        if deep:
            sort = task_sort(query.sort)
            order = [c.desc() if sort.descending else c.asc() for c in sort.columns]
            last = await session.execute(
                select(*sort.columns)
                .where(Task.project_id == project_id)
                .order_by(*order)
                .offset(DEEP - 1)
                .limit(1)
            )
            query.cursor = encode_cursor(sort, last.one())
        await list_tasks(session, ADMIN, project_id, query)

    return run


async def offset_page(session: AsyncSession) -> None:
    """The deep page as Module 5 fetched it, for comparison with the cursor."""
    query = select(Task).where(Task.project_id == LARGE).order_by(Task.created_at, Task.id)
    await session.execute(query.limit(51).offset(DEEP))


CASES: dict[str, Case] = {
    "Newest tasks, large project": task_list(LARGE, sort="-created_at"),
    "Newest tasks, typical project": task_list(TYPICAL, sort="-created_at"),
    "By creation, deep page, cursor": task_list(LARGE, deep=True),
    "By creation, deep page, offset": offset_page,
    "By due date, first page": task_list(LARGE, sort="due_date"),
    "By due date, deep page": task_list(LARGE, sort="due_date", deep=True),
    "By due date, descending": task_list(LARGE, sort="-due_date"),
    "By priority, first page": task_list(LARGE, sort="-priority"),
    "Filter: one assignee, to do": task_list(LARGE, assignee_id=5, status="todo"),
    "Search, common word": task_list(LARGE, search="login"),
    "Search, rare text": task_list(LARGE, search="printer 55"),
    "Search, no match": task_list(LARGE, search="kubernetes"),
    "Task counts, large project": lambda s: get_project_detail(
        s, TaskCountCache(None), ADMIN, LARGE
    ),
    "Unassign a removed member": lambda s: remove_member(s, ADMIN, 1, 5),
}


async def capture(connection: AsyncConnection, case: Case) -> Statement:
    """Run a service call and return the last statement it sent that uses the tasks table."""
    statements: list[Statement] = []

    def remember(_c: Any, _cur: Any, sql: str, parameters: Any, _ctx: Any, _many: bool) -> None:
        if "FROM tasks" in sql or "UPDATE tasks" in sql:
            statements.append((sql, parameters))

    event.listen(connection.sync_connection, "before_cursor_execute", remember)
    try:
        async with AsyncSession(connection, join_transaction_mode="create_savepoint") as session:
            await case(session)
    finally:
        event.remove(connection.sync_connection, "before_cursor_execute", remember)
    return statements[-1]


async def explain(connection: AsyncConnection, statement: Statement) -> dict[str, Any]:
    sql, parameters = statement
    # The savepoint undoes the UPDATE, because EXPLAIN ANALYZE really runs the statement.
    savepoint = await connection.begin_nested()
    result = await connection.exec_driver_sql(
        f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {sql}", parameters
    )
    value = result.scalar_one()
    await savepoint.rollback()
    return (json.loads(value) if isinstance(value, str) else value)[0]


def count_rows(root: dict[str, Any]) -> int:
    """Rows returned, or changed by an UPDATE. Zero would mean the case measures nothing."""
    node = root["Plans"][0] if root["Node Type"] == "ModifyTable" else root
    return round(node["Actual Rows"] * node["Actual Loops"])


def describe(node: dict[str, Any]) -> str:
    """Name the scans and sorts in a plan, for example "Sort < Seq Scan"."""
    index = f" {node['Index Name']}" if "Index Name" in node else ""
    keep = "Scan" in node["Node Type"] or "Sort" in node["Node Type"]
    parts = [node["Node Type"] + index] if keep else []
    return " < ".join(parts + [d for d in map(describe, node.get("Plans", [])) if d])


async def measure(statement: Statement) -> Result:
    engine = create_async_engine(perf_database_url(), poolclass=pool.NullPool)
    async with engine.connect() as connection:
        # The first run fills the caches and is not counted.
        plans = [await explain(connection, statement) for _ in range(RUNS + 1)][1:]
        await connection.rollback()
    await engine.dispose()
    root = plans[-1]["Plan"]
    pages = root["Shared Hit Blocks"] + root["Shared Read Blocks"]
    return Result(
        median(plan["Execution Time"] for plan in plans), pages, count_rows(root), describe(root)
    )


async def measure_insert() -> Result:
    """Time adding 10,000 tasks in one statement, then undo it."""
    copy = """
        INSERT INTO tasks (project_id, title, created_by, assignee_id, due_date)
        SELECT project_id, title, created_by, assignee_id, due_date FROM tasks WHERE id <= 10000
    """
    return await measure((copy, ()))


async def use_indexes(statements: list[str]) -> int:
    """Replace every index on tasks except the primary key, and return the new ones' size."""
    engine = autocommit_engine(perf_database_url())
    async with engine.connect() as connection:
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        secondary = """
            FROM pg_index WHERE indrelid = 'tasks'::regclass AND NOT indisprimary
        """
        names = await connection.scalars(text(f"SELECT indexrelid::regclass::text {secondary}"))
        for name in names.all():
            await connection.execute(text(f"DROP INDEX {name}"))
        for statement in statements:
            await connection.execute(text(statement))
        # Removes rows left by undone writes and refreshes the planner's statistics.
        await connection.execute(text("VACUUM ANALYZE tasks"))
        size = await connection.scalar(
            text(f"SELECT coalesce(sum(pg_relation_size(indexrelid)), 0) {secondary}")
        )
    await engine.dispose()
    return int(size)


def table_row(name: str, result: Result) -> str:
    time = f"{result.milliseconds:.2f}"
    return f"| {name} | {time} | {result.pages} | {result.rows} | {result.plan} |"


async def main() -> None:
    engine = create_async_engine(perf_database_url(), poolclass=pool.NullPool)
    statements = {}
    async with engine.connect() as connection:
        # The outer transaction undoes what the services commit, such as removing a member.
        await connection.begin()
        for name, case in CASES.items():
            statements[name] = await capture(connection, case)
        version = await connection.scalar(text("SHOW server_version"))
        await connection.rollback()
    await engine.dispose()

    print(f"PostgreSQL {version}, median of {RUNS} runs")
    for configuration, indexes in CONFIGURATIONS.items():
        size = await use_indexes(indexes)
        print(f"\n## {configuration} (indexes: {size / 2**20:.1f} MB)\n")
        print("| Query | ms | Pages | Rows | Plan |\n|---|---|---|---|---|")
        for name, statement in statements.items():
            print(table_row(name, await measure(statement)))
        print(table_row("Insert 10,000 tasks", await measure_insert()))


if __name__ == "__main__":
    asyncio.run(main())
