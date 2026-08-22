"""add category ondelete set null and category endpoints

Revision ID: 6489e693e67f
Revises: 373a510f904e
Create Date: 2026-08-22 04:55:15.108701

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '6489e693e67f'
down_revision: Union[str, Sequence[str], None] = '373a510f904e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    Task.category_id's FK had no ON DELETE behavior, so deleting a category
    left tasks with a dangling category_id. SQLite can't ALTER an existing
    FK constraint in place, so this recreates the tasks table (via batch
    mode) with category_id's FK carrying ON DELETE SET NULL. copy_from gives
    batch mode a baseline that omits the old anonymous category_id FK (so it
    isn't carried forward unnamed) while explicitly preserving the table's
    other FKs (owner_id, recurrence_parent_id) exactly as they are today.
    """
    clean_tasks = sa.Table(
        "tasks",
        sa.MetaData(),
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("category_id", sa.Integer(), nullable=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(length=11), nullable=False, server_default="TODO"),
        sa.Column("start_datetime", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_minutes", sa.Integer(), nullable=True),
        sa.Column("google_calendar_event_id", sa.String(), nullable=True),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column("importance", sa.String(length=8), nullable=True),
        sa.Column("recurrence_rule", sa.String(), nullable=True),
        sa.Column(
            "recurrence_parent_id",
            sa.Integer(),
            sa.ForeignKey("tasks.id", name="fk_tasks_recurrence_parent_id_tasks"),
            nullable=True,
        ),
    )

    with op.batch_alter_table("tasks", recreate="always", copy_from=clean_tasks) as batch_op:
        batch_op.create_foreign_key(
            "fk_tasks_category_id_categories", "categories", ["category_id"], ["id"], ondelete="SET NULL"
        )
        batch_op.create_index("ix_tasks_id", ["id"])


def downgrade() -> None:
    """Downgrade schema."""
    clean_tasks = sa.Table(
        "tasks",
        sa.MetaData(),
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("category_id", sa.Integer(), nullable=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(length=11), nullable=False, server_default="TODO"),
        sa.Column("start_datetime", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_minutes", sa.Integer(), nullable=True),
        sa.Column("google_calendar_event_id", sa.String(), nullable=True),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column("importance", sa.String(length=8), nullable=True),
        sa.Column("recurrence_rule", sa.String(), nullable=True),
        sa.Column(
            "recurrence_parent_id",
            sa.Integer(),
            sa.ForeignKey("tasks.id", name="fk_tasks_recurrence_parent_id_tasks"),
            nullable=True,
        ),
    )

    with op.batch_alter_table("tasks", recreate="always", copy_from=clean_tasks) as batch_op:
        batch_op.create_foreign_key("fk_tasks_category_id_categories", "categories", ["category_id"], ["id"])
        batch_op.create_index("ix_tasks_id", ["id"])
