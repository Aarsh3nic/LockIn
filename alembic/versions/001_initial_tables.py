"""001 initial schema: users, tutor_slots, appointments, idempotency_records

Revision ID: 001
Revises:
"""
import sqlalchemy as sa
from alembic import op

revision = "001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("username", sa.String(64), nullable=False, unique=True),
        sa.Column("display_name", sa.String(100), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("credits", sa.Integer, nullable=False, server_default="0"),
        sa.Column("hours_earned", sa.Float, nullable=False, server_default="0"),
        sa.CheckConstraint("role IN ('student','tutor')", name="ck_users_role"),
        sa.CheckConstraint("credits >= 0", name="ck_users_credits_nonneg"),  # last line of defence
    )
    op.create_table(
        "tutor_slots",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("tutor_id", sa.String(32), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("course_code", sa.String(16), nullable=False),
        sa.Column("location", sa.String(200), nullable=False),
        sa.Column("start_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_minutes", sa.Integer, nullable=False, server_default="15"),
        sa.Column("status", sa.String(16), nullable=False, server_default="open"),
        sa.CheckConstraint("status IN ('open','booked','removed')", name="ck_slots_status"),
    )
    op.create_index("ix_slots_course_start", "tutor_slots", ["course_code", "start_time"])
    op.create_table(
        "appointments",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("slot_id", sa.String(32), sa.ForeignKey("tutor_slots.id"), nullable=False),
        sa.Column("student_id", sa.String(32), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('confirmed','cancelled','completed')",
                           name="ck_appointments_status"),
    )
    op.create_index("ix_appointments_student", "appointments", ["student_id"])
    # DB-level safety net: at most ONE live appointment per slot, even if app code were buggy.
    live = sa.text("status <> 'cancelled'")
    op.create_index("uq_live_appointment_per_slot", "appointments", ["slot_id"], unique=True,
                    postgresql_where=live, sqlite_where=live)
    op.create_table(
        "idempotency_records",
        sa.Column("user_id", sa.String(32), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("idempotency_key", sa.String(128), primary_key=True),
        sa.Column("operation", sa.String(100), nullable=False),
        sa.Column("status_code", sa.Integer, nullable=False),
        sa.Column("response_json", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("idempotency_records")
    op.drop_index("uq_live_appointment_per_slot", table_name="appointments")
    op.drop_index("ix_appointments_student", table_name="appointments")
    op.drop_table("appointments")
    op.drop_index("ix_slots_course_start", table_name="tutor_slots")
    op.drop_table("tutor_slots")
    op.drop_table("users")
