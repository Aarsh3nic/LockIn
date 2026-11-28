"""003 credit ledger: append-only record of every credit movement

Revision ID: 003
Revises: 002

Every change to users.credits writes one row here in the SAME transaction, so
sum(amount) per user always equals users.credits (checked by scripts/show_ledger.py --check).
Existing databases get one opening `allocation` row per user with a positive balance.
"""
import sqlalchemy as sa
from alembic import op

revision = "003"
down_revision = "002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "credit_transactions",
        # Integer, monotonically increasing id = a total order for the ledger, even when
        # several rows are written in the same transaction (same timestamp).
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(32), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("amount", sa.Integer, nullable=False),
        sa.Column("reason", sa.String(16), nullable=False),
        sa.Column("appointment_id", sa.String(32), sa.ForeignKey("appointments.id"), nullable=True),
        sa.Column("balance_after", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("reason IN ('allocation','hold','release','refund')",
                           name="ck_credit_tx_reason"),
        sa.CheckConstraint("amount <> 0", name="ck_credit_tx_amount_nonzero"),
        sa.CheckConstraint("balance_after >= 0", name="ck_credit_tx_balance_nonneg"),
    )
    op.create_index("ix_credit_tx_user_created", "credit_transactions", ["user_id", "created_at"])

    # Backfill: an already-populated database must reconcile from day one.
    op.execute(sa.text(
        "INSERT INTO credit_transactions (user_id, amount, reason, appointment_id, balance_after, created_at) "
        "SELECT id, credits, 'allocation', NULL, credits, CURRENT_TIMESTAMP FROM users WHERE credits > 0"))


def downgrade() -> None:
    op.drop_index("ix_credit_tx_user_created", table_name="credit_transactions")
    op.drop_table("credit_transactions")
