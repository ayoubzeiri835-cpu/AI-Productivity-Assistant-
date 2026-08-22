"""make category per-user

Revision ID: e0f5ce60c46d
Revises: e84cc1b0b030
Create Date: 2026-08-22 04:00:12.649168

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e0f5ce60c46d'
down_revision: Union[str, Sequence[str], None] = 'e84cc1b0b030'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    Categories become per-user: uniqueness moves from a global UNIQUE(name)
    to a composite UNIQUE(owner_id, name), and every category now requires
    an owner. This project is local/dev-only with no production category
    data, so instead of guessing an owner for pre-existing rows we treat
    existing category data (and any dangling task.category_id references
    to it) as disposable dev/test data and reset it. Inspection at the
    time this migration was written found the local app.db categories
    table empty (0 rows), so no real data is lost by this reset.
    """
    op.execute("UPDATE tasks SET category_id = NULL")
    op.execute("DELETE FROM categories")

    # SQLite bakes UNIQUE(name) into the CREATE TABLE statement as an
    # anonymous constraint, which cannot be dropped via a plain ALTER TABLE.
    # copy_from gives batch mode a clean baseline (without that anonymous
    # constraint) to recreate the table around, instead of trying to carry
    # the old unnamed constraint forward.
    clean_categories = sa.Table(
        "categories",
        sa.MetaData(),
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
    )

    with op.batch_alter_table("categories", recreate="always", copy_from=clean_categories) as batch_op:
        batch_op.add_column(sa.Column("owner_id", sa.Integer(), nullable=False))
        batch_op.create_foreign_key("fk_categories_owner_id_users", "users", ["owner_id"], ["id"])
        batch_op.create_unique_constraint("uq_category_owner_name", ["owner_id", "name"])
        batch_op.create_index("ix_categories_id", ["id"])


def downgrade() -> None:
    """Downgrade schema.

    Reverses TICKET-9: drops owner_id/its FK and the composite uniqueness,
    restoring a global UNIQUE(name). As with upgrade, existing category
    rows are reset first since per-user names may collide once ownership
    is removed.
    """
    op.execute("DELETE FROM categories")

    clean_categories = sa.Table(
        "categories",
        sa.MetaData(),
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=False),
    )

    with op.batch_alter_table("categories", recreate="always", copy_from=clean_categories) as batch_op:
        batch_op.drop_column("owner_id")
        batch_op.create_unique_constraint("uq_categories_name", ["name"])
        batch_op.create_index("ix_categories_id", ["id"])
