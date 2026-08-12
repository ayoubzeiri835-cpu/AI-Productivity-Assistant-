"""merge_heads

Revision ID: e4ae70c52ce6
Revises: 91107a94d8c0, f5c8d1e0d9af
Create Date: 2026-08-12 17:22:34.751792

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e4ae70c52ce6'
down_revision: Union[str, Sequence[str], None] = ('91107a94d8c0', 'f5c8d1e0d9af')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
