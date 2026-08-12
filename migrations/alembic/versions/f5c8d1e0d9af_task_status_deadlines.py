"""Add task status and deadline metadata.\n\nRevision ID: f5c8d1e0d9af\nRevises: 557c462caa7e\nCreate Date: 2026-08-12 00:00:00.000000\n\n"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f5c8d1e0d9af"
down_revision: Union[str, Sequence[str], None] = "557c462caa7e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("status", sa.String(length=20), nullable=False, server_default="TODO"))
    op.add_column("tasks", sa.Column("start_datetime", sa.DateTime(timezone=True), nullable=True))
    op.add_column("tasks", sa.Column("deadline", sa.DateTime(timezone=True), nullable=True))
    op.add_column("tasks", sa.Column("estimated_duration", sa.Integer(), nullable=True, server_default="0"))

    op.execute(
        """
        UPDATE tasks
        SET status = CASE
            WHEN is_completed = 1 THEN 'COMPLETED'
            ELSE 'TODO'
        END
        WHERE status IS NULL OR status = ''
        """
    )

    op.alter_column("tasks", "status", existing_type=sa.String(length=20), nullable=False, server_default="TODO")
    op.drop_column("tasks", "is_completed")


def downgrade() -> None:
    op.add_column("tasks", sa.Column("is_completed", sa.Boolean(), nullable=True, server_default=sa.false()))
    op.execute(
        """
        UPDATE tasks
        SET is_completed = CASE
            WHEN status = 'COMPLETED' THEN 1
            ELSE 0
        END
        """
    )
    op.drop_column("tasks", "estimated_duration")
    op.drop_column("tasks", "deadline")
    op.drop_column("tasks", "start_datetime")
    op.drop_column("tasks", "status")
