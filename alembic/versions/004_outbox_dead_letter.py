"""004 transactional outbox + dead-letter tables (foreign notification service)

Revision ID: 004
Revises: 003

An outbox row is written in the SAME transaction as the booking/cancellation, so the
event exists if and only if the business change committed. A background worker
(app/worker.py) delivers it later, off the request's critical path.
"""
import sqlalchemy as sa
from alembic import op

revision = "004"
down_revision = "003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "outbox",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("aggregate_id", sa.String(32), nullable=False),        # appointment id
        sa.Column("payload", sa.Text, nullable=False),                    # JSON
        sa.Column("idempotency_key", sa.String(80), nullable=False, unique=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column("correlation_id", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('pending','sent','dead')", name="ck_outbox_status"),
    )
    op.create_index("ix_outbox_due", "outbox", ["status", "next_attempt_at"])
    op.create_table(
        "dead_letters",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("outbox_id", sa.Integer, sa.ForeignKey("outbox.id"), nullable=False, unique=True),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("payload", sa.Text, nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column("audit_status", sa.String(32), nullable=False,
                  server_default="FAILED_MANUAL_AUDIT"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("audit_status IN ('FAILED_MANUAL_AUDIT','REQUEUED','RESOLVED')",
                           name="ck_dead_letters_audit_status"),
    )


def downgrade() -> None:
    op.drop_table("dead_letters")
    op.drop_index("ix_outbox_due", table_name="outbox")
    op.drop_table("outbox")
