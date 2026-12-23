import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.tasks.models import Task
from app.tasks.schemas import TaskSort
from app.tasks.service import task_sort

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("sort", "index"),
    [
        (TaskSort.CREATED_AT, "ix_tasks_project_id_created_at_id"),
        (TaskSort.CREATED_AT_DESC, "ix_tasks_project_id_created_at_id"),
        (TaskSort.DUE_DATE, "ix_tasks_project_id_due_date_id"),
    ],
)
async def test_index_provides_the_sort_order(
    session: AsyncSession, sort: TaskSort, index: str
) -> None:
    """The query and the index must use the same expression, or the index is silently ignored."""
    order = task_sort(sort)
    columns = [c.desc() if order.descending else c.asc() for c in order.columns]
    query = select(Task.id).where(Task.project_id == 1).order_by(*columns).limit(51)
    sql = query.compile(dialect=session.get_bind().dialect, compile_kwargs={"literal_binds": True})
    # The test table is tiny, so PostgreSQL would normally scan and sort it instead.
    for setting in ("enable_seqscan", "enable_sort", "enable_bitmapscan"):
        await session.execute(text(f"SET LOCAL {setting} = off"))

    plan = "\n".join(await session.scalars(text(f"EXPLAIN {sql}")))

    assert index in plan
    assert "Sort" not in plan
