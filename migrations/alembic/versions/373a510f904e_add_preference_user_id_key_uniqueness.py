"""add preference user_id key uniqueness

Revision ID: 373a510f904e
Revises: 55dcbbc5801e
Create Date: 2026-08-22 04:43:59.602961

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '373a510f904e'
down_revision: Union[str, Sequence[str], None] = '55dcbbc5801e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    Adds UNIQUE(user_id, key) so a user can't have two conflicting rows for
    the same preference key. No pre-existing constraint to replace here (the
    preferences table currently has none), and the local dev database has no
    duplicate (user_id, key) rows at the time this migration was written, so
    no data cleanup step is needed. If a duplicate did exist, this migration
    would fail loudly rather than silently dropping a row.
    """
    with op.batch_alter_table("preferences") as batch_op:
        batch_op.create_unique_constraint("uq_preference_user_id_key", ["user_id", "key"])


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("preferences") as batch_op:
        batch_op.drop_constraint("uq_preference_user_id_key", type_="unique")
