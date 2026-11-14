"""002 add `version` column to tutor_slots (optimistic locking)

Revision ID: 002
Revises: 001

(The outbox / dead-letter tables from the proposal arrive in a later migration 003.)
"""
import sqlalchemy as sa
from alembic import op

revision = "002"
down_revision = "001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Every existing slot starts at version 1; each successful write bumps it by 1.
    op.add_column("tutor_slots",
                  sa.Column("version", sa.Integer, nullable=False, server_default="1"))


def downgrade() -> None:
    with op.batch_alter_table("tutor_slots") as batch:  # batch mode = SQLite-safe DROP COLUMN
        batch.drop_column("version")
