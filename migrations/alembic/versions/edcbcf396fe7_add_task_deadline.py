"""add task deadline

Revision ID: edcbcf396fe7
Revises: 5bf203119a23
Create Date: 2026-08-22 02:04:30.402176

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'edcbcf396fe7'
down_revision: Union[str, Sequence[str], None] = '5bf203119a23'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('tasks', sa.Column('deadline', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('tasks', 'deadline')
