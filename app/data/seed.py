"""Demo data.  Run with:  python -m app.data.seed     (safe to run twice)

Creates 10 students, 2 tutors, some open slots, and two pre-booked appointments
for student_a (used to demo the IDOR defence and the 24-hour cancellation rule).
All demo accounts share the password in SEED_PASSWORD (default: lockin-demo).
"""
from datetime import timedelta

from sqlalchemy import select

from app.config import get_settings
from app.domain.models import BOOKING_COST_CREDITS, CreditReason, Role, utcnow
from app.domain.security import hash_password

from .database import make_engine, make_session_factory
from .orm import AppointmentRow, CreditTransactionRow, SlotRow, UserRow

STUDENTS = ["student_a", "student_b", "student_c", "student_d", "student_e",
            "student_f", "student_g", "student_h", "student_i", "student_j"]
STARTING_CREDITS = 10


def main() -> None:
    settings = get_settings()
    session_factory = make_session_factory(make_engine(settings.database_url))
    with session_factory() as s:
        if s.scalars(select(UserRow).limit(1)).first():
            print("Database already seeded - nothing to do.")
            return

        pw = hash_password(settings.seed_password)
        for name in STUDENTS:
            s.add(UserRow(id=f"u_{name}", username=name, role=Role.STUDENT.value,
                          display_name=name.replace("_", " ").title(),
                          password_hash=pw, credits=STARTING_CREDITS, hours_earned=0.0))
        s.add(UserRow(id="u_tutor_1", username="tutor_1", role=Role.TUTOR.value,
                      display_name="Tara Tutor", password_hash=pw, credits=0, hours_earned=0.0))
        s.add(UserRow(id="u_tutor_2", username="tutor_2", role=Role.TUTOR.value,
                      display_name="Theo Tutor", password_hash=pw, credits=0, hours_earned=0.0))
        s.flush()
        for name in STUDENTS:  # ledger: every credit in the system starts as an allocation
            s.add(CreditTransactionRow(user_id=f"u_{name}", amount=STARTING_CREDITS,
                                       reason=CreditReason.ALLOCATION.value,
                                       balance_after=STARTING_CREDITS, created_at=utcnow()))
        s.flush()

        now = utcnow().replace(minute=0, second=0, microsecond=0)

        def slot(sid, tutor, course, loc, delta, status="open", version=1):
            s.add(SlotRow(id=sid, tutor_id=tutor, course_code=course, location=loc,
                          start_time=now + delta, duration_minutes=15,
                          status=status, version=version))

        slot("s_demo_math1", "u_tutor_1", "MATH 204", "Library, room 3", timedelta(days=3))
        slot("s_demo_math2", "u_tutor_1", "MATH 204", "Library, room 3", timedelta(days=3, minutes=15))
        slot("s_demo_comp1", "u_tutor_1", "COMP 232", "Online (meet.example.org/lockin)", timedelta(days=4))
        slot("s_demo_phys1", "u_tutor_2", "PHYS 284", "Science hall, atrium", timedelta(days=5))
        slot("s_demo_chem1", "u_tutor_2", "CHEM 205", "Online (meet.example.org/lockin)", timedelta(days=6))
        slot("s_demo_booked", "u_tutor_1", "MATH 204", "Library, room 3", timedelta(days=7),
             status="booked", version=2)
        slot("s_demo_soon", "u_tutor_2", "COMP 232", "Online (meet.example.org/lockin)",
             timedelta(hours=3), status="booked", version=2)
        s.flush()

        balance = STARTING_CREDITS
        for aid, sid in (("a_demo_1", "s_demo_booked"), ("a_demo_soon", "s_demo_soon")):
            s.add(AppointmentRow(id=aid, slot_id=sid, student_id="u_student_a",
                                 status="confirmed", created_at=utcnow()))
            s.flush()
            balance -= BOOKING_COST_CREDITS
            s.add(CreditTransactionRow(user_id="u_student_a", amount=-BOOKING_COST_CREDITS,
                                       reason=CreditReason.HOLD.value, appointment_id=aid,
                                       balance_after=balance, created_at=utcnow()))
        s.get(UserRow, "u_student_a").credits = balance
        s.commit()
    print("Seeded: 10 students, 2 tutors, 7 slots, 2 appointments.")
    print(f"Demo password for every account: {settings.seed_password}")


if __name__ == "__main__":
    main()
