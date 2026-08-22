"""add task recurrence rule and recurrence parent

Revision ID: e84cc1b0b030
Revises: 29fc5a4c2a44
Create Date: 2026-08-22 03:40:54.826808

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e84cc1b0b030'
down_revision: Union[str, Sequence[str], None] = '29fc5a4c2a44'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("tasks", sa.Column("recurrence_rule", sa.String(), nullable=True))
    op.add_column("tasks", sa.Column("recurrence_parent_id", sa.Integer(), nullable=True))
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.create_foreign_key(
            "fk_tasks_recurrence_parent_id_tasks",
            "tasks",
            ["recurrence_parent_id"],
            ["id"],
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.drop_constraint("fk_tasks_recurrence_parent_id_tasks", type_="foreignkey")
    op.drop_column("tasks", "recurrence_parent_id")
    op.drop_column("tasks", "recurrence_rule")
