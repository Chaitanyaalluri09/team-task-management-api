"""add task list indexes

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-23 12:58:50.300338
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index(op.f("ix_tasks_project_id"), table_name="tasks")
    op.create_index(
        "ix_tasks_project_id_assignee_id", "tasks", ["project_id", "assignee_id"], unique=False
    )
    op.create_index(
        "ix_tasks_project_id_created_at_id",
        "tasks",
        ["project_id", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_tasks_project_id_due_date_id",
        "tasks",
        ["project_id", sa.literal_column("coalesce(due_date, 'infinity'::date)"), "id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_tasks_project_id_due_date_id", table_name="tasks")
    op.drop_index("ix_tasks_project_id_created_at_id", table_name="tasks")
    op.drop_index("ix_tasks_project_id_assignee_id", table_name="tasks")
    op.create_index(op.f("ix_tasks_project_id"), "tasks", ["project_id"], unique=False)
