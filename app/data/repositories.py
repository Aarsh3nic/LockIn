"""Repositories: the ONLY place SQL / ORM statements live.

They implement the ports declared in app/domain/ports.py and translate between
ORM rows and pure domain objects.
"""
from __future__ import annotations

import json

from sqlalchemy import and_, select, text, update
from sqlalchemy.orm import Session, aliased, sessionmaker

from app.domain.models import (
    Appointment, AppointmentStatus, AppointmentView, CreditReason, CreditTransaction, DeadLetter,
    EventType, IdempotencyRecord, OutboxMessage, OutboxStatus, Role, SlotStatus, TutorSlot, User,
    ensure_utc,
)

from .orm import (
    AppointmentRow, CreditTransactionRow, DeadLetterRow, IdempotencyRow, OutboxRow, SlotRow,
    UserRow,
)


def _user(r: UserRow) -> User:
    return User(r.id, r.username, r.display_name, Role(r.role), r.credits,
                r.hours_earned, r.password_hash)


def _slot(r: SlotRow, tutor_name: str | None = None) -> TutorSlot:
    return TutorSlot(
        id=r.id, tutor_id=r.tutor_id, course_code=r.course_code, location=r.location,
        start_time=ensure_utc(r.start_time), status=SlotStatus(r.status), version=r.version,
        duration_minutes=r.duration_minutes, tutor_name=tutor_name)


def _appointment(r: AppointmentRow) -> Appointment:
    return Appointment(r.id, r.slot_id, r.student_id, AppointmentStatus(r.status),
                       ensure_utc(r.created_at))


class SqlUserRepository:
    def __init__(self, s: Session):
        self.s = s

    def get(self, user_id):
        row = self.s.get(UserRow, user_id)
        return _user(row) if row else None

    def get_by_username(self, username):
        row = self.s.scalars(select(UserRow).where(UserRow.username == username)).first()
        return _user(row) if row else None

    def debit_credits(self, user_id, amount):
        # Atomic: the WHERE clause is the guard, so credits can never go negative.
        res = self.s.execute(
            update(UserRow).where(UserRow.id == user_id, UserRow.credits >= amount)
            .values(credits=UserRow.credits - amount)
            .execution_options(synchronize_session=False))
        return res.rowcount == 1

    def credit(self, user_id, credits, hours):
        self.s.execute(
            update(UserRow).where(UserRow.id == user_id)
            .values(credits=UserRow.credits + credits, hours_earned=UserRow.hours_earned + hours)
            .execution_options(synchronize_session=False))

    def balance(self, user_id):
        # A column SELECT always goes to the database (Session.get could return a cached,
        # stale object after the bulk UPDATEs above).
        return self.s.scalar(select(UserRow.credits).where(UserRow.id == user_id))


class SqlSlotRepository:
    def __init__(self, s: Session):
        self.s = s

    def get(self, slot_id):
        row = self.s.execute(
            select(SlotRow, UserRow.display_name)
            .join(UserRow, SlotRow.tutor_id == UserRow.id).where(SlotRow.id == slot_id)).first()
        return _slot(row[0], row[1]) if row else None

    def list(self, course_code, location, starts_after, starts_before, tutor_id, status):
        stmt = select(SlotRow, UserRow.display_name).join(UserRow, SlotRow.tutor_id == UserRow.id)
        if status == "all":
            stmt = stmt.where(SlotRow.status != SlotStatus.REMOVED.value)
        else:
            stmt = stmt.where(SlotRow.status == status)
        if course_code:
            stmt = stmt.where(SlotRow.course_code == course_code)
        if location:
            stmt = stmt.where(SlotRow.location.ilike(f"%{location}%"))
        if starts_after:
            stmt = stmt.where(SlotRow.start_time > ensure_utc(starts_after))
        if starts_before:
            stmt = stmt.where(SlotRow.start_time < ensure_utc(starts_before))
        if tutor_id:
            stmt = stmt.where(SlotRow.tutor_id == tutor_id)
        stmt = stmt.order_by(SlotRow.start_time).limit(200)
        return [_slot(r, name) for r, name in self.s.execute(stmt).all()]

    def for_tutor_between(self, tutor_id, start, end):
        """The tutor's slots (any status except removed) starting within [start, end]."""
        stmt = (select(SlotRow, UserRow.display_name).join(UserRow, SlotRow.tutor_id == UserRow.id)
                .where(SlotRow.tutor_id == tutor_id, SlotRow.status != SlotStatus.REMOVED.value,
                       SlotRow.start_time >= ensure_utc(start), SlotRow.start_time <= ensure_utc(end))
                .order_by(SlotRow.start_time))
        return [_slot(r, name) for r, name in self.s.execute(stmt).all()]

    def add(self, slot):
        self.s.add(SlotRow(
            id=slot.id, tutor_id=slot.tutor_id, course_code=slot.course_code,
            location=slot.location, start_time=ensure_utc(slot.start_time),
            duration_minutes=slot.duration_minutes, status=slot.status.value,
            version=slot.version))

    # ---- optimistic offline lock: every write is a conditional UPDATE ----
    def reserve(self, slot_id, expected_version):
        res = self.s.execute(
            update(SlotRow)
            .where(and_(SlotRow.id == slot_id, SlotRow.version == expected_version,
                        SlotRow.status == SlotStatus.OPEN.value))
            .values(status=SlotStatus.BOOKED.value, version=SlotRow.version + 1)
            .execution_options(synchronize_session=False))
        return res.rowcount == 1

    def release(self, slot_id):
        res = self.s.execute(
            update(SlotRow)
            .where(SlotRow.id == slot_id, SlotRow.status == SlotStatus.BOOKED.value)
            .values(status=SlotStatus.OPEN.value, version=SlotRow.version + 1)
            .execution_options(synchronize_session=False))
        return res.rowcount == 1

    def update_if_open(self, slot_id, expected_version, changes):
        res = self.s.execute(
            update(SlotRow)
            .where(SlotRow.id == slot_id, SlotRow.version == expected_version,
                   SlotRow.status == SlotStatus.OPEN.value)
            .values(**changes, version=SlotRow.version + 1)
            .execution_options(synchronize_session=False))
        return res.rowcount == 1

    def remove_if_open(self, slot_id, expected_version):
        # Soft delete keeps cancelled-appointment history (foreign keys) intact.
        res = self.s.execute(
            update(SlotRow)
            .where(SlotRow.id == slot_id, SlotRow.version == expected_version,
                   SlotRow.status == SlotStatus.OPEN.value)
            .values(status=SlotStatus.REMOVED.value, version=SlotRow.version + 1)
            .execution_options(synchronize_session=False))
        return res.rowcount == 1


class SqlAppointmentRepository:
    def __init__(self, s: Session):
        self.s = s

    def add(self, a):
        self.s.add(AppointmentRow(id=a.id, slot_id=a.slot_id, student_id=a.student_id,
                                  status=a.status.value, created_at=ensure_utc(a.created_at)))

    def get(self, appointment_id):
        row = self.s.get(AppointmentRow, appointment_id)
        return _appointment(row) if row else None

    def set_status_if(self, appointment_id, expected, new):
        res = self.s.execute(
            update(AppointmentRow)
            .where(AppointmentRow.id == appointment_id, AppointmentRow.status == expected)
            .values(status=new).execution_options(synchronize_session=False))
        return res.rowcount == 1

    def _views(self, condition) -> list[AppointmentView]:
        tutor, student = aliased(UserRow), aliased(UserRow)
        stmt = (select(AppointmentRow, SlotRow, tutor.display_name, student.display_name)
                .join(SlotRow, AppointmentRow.slot_id == SlotRow.id)
                .join(tutor, SlotRow.tutor_id == tutor.id)
                .join(student, AppointmentRow.student_id == student.id)
                .where(condition).order_by(SlotRow.start_time).limit(200))
        return [AppointmentView(_appointment(a), _slot(sl, tname), sname)
                for a, sl, tname, sname in self.s.execute(stmt).all()]

    def list_for_student(self, student_id):
        return self._views(AppointmentRow.student_id == student_id)

    def list_for_tutor(self, tutor_id):
        return self._views(SlotRow.tutor_id == tutor_id)


class SqlIdempotencyRepository:
    def __init__(self, s: Session):
        self.s = s

    def get(self, user_id, key):
        r = self.s.get(IdempotencyRow, (user_id, key))
        if r is None:
            return None
        return IdempotencyRecord(r.user_id, r.idempotency_key, r.operation, r.status_code,
                                 r.response_json, ensure_utc(r.created_at))

    def add(self, rec):
        self.s.add(IdempotencyRow(
            user_id=rec.user_id, idempotency_key=rec.idempotency_key, operation=rec.operation,
            status_code=rec.status_code, response_json=rec.response_json,
            created_at=ensure_utc(rec.created_at)))


class SqlCreditLedgerRepository:
    """Append-only ledger: only INSERT and SELECT, never UPDATE or DELETE."""

    def __init__(self, s: Session):
        self.s = s

    def add(self, tx):
        self.s.add(CreditTransactionRow(
            user_id=tx.user_id, amount=tx.amount, reason=tx.reason.value,
            appointment_id=tx.appointment_id, balance_after=tx.balance_after,
            created_at=ensure_utc(tx.created_at)))

    def list_for_user(self, user_id, limit):
        rows = self.s.scalars(
            select(CreditTransactionRow).where(CreditTransactionRow.user_id == user_id)
            .order_by(CreditTransactionRow.id.desc()).limit(limit))
        return [CreditTransaction(user_id=r.user_id, amount=r.amount, reason=CreditReason(r.reason),
                                  balance_after=r.balance_after, appointment_id=r.appointment_id,
                                  created_at=ensure_utc(r.created_at), id=r.id) for r in rows]


def _outbox(r: OutboxRow) -> OutboxMessage:
    return OutboxMessage(
        event_type=EventType(r.event_type), aggregate_id=r.aggregate_id,
        payload=json.loads(r.payload), idempotency_key=r.idempotency_key,
        status=OutboxStatus(r.status), attempts=r.attempts,
        next_attempt_at=ensure_utc(r.next_attempt_at), last_error=r.last_error,
        correlation_id=r.correlation_id, created_at=ensure_utc(r.created_at),
        sent_at=ensure_utc(r.sent_at) if r.sent_at else None, id=r.id)


class SqlOutboxRepository:
    def __init__(self, s: Session):
        self.s = s

    def add(self, m):
        self.s.add(OutboxRow(
            event_type=m.event_type.value, aggregate_id=m.aggregate_id,
            payload=json.dumps(m.payload), idempotency_key=m.idempotency_key,
            status=m.status.value, attempts=m.attempts,
            next_attempt_at=ensure_utc(m.next_attempt_at), correlation_id=m.correlation_id,
            created_at=ensure_utc(m.created_at)))

    def get(self, message_id):
        r = self.s.get(OutboxRow, message_id)
        return _outbox(r) if r else None

    def due(self, now, limit):
        rows = self.s.scalars(
            select(OutboxRow).where(OutboxRow.status == OutboxStatus.PENDING.value,
                                    OutboxRow.next_attempt_at <= ensure_utc(now))
            .order_by(OutboxRow.id).limit(limit))
        return [_outbox(r) for r in rows]

    def claim(self, message_id, expected_attempts, now, lease_until):
        # Optimistic claim: only one worker can move `attempts` from N to N+1.
        res = self.s.execute(
            update(OutboxRow)
            .where(OutboxRow.id == message_id, OutboxRow.status == OutboxStatus.PENDING.value,
                   OutboxRow.attempts == expected_attempts,
                   OutboxRow.next_attempt_at <= ensure_utc(now))
            .values(attempts=OutboxRow.attempts + 1, next_attempt_at=ensure_utc(lease_until))
            .execution_options(synchronize_session=False))
        return res.rowcount == 1

    def mark_sent(self, message_id, now):
        self.s.execute(update(OutboxRow).where(OutboxRow.id == message_id)
                       .values(status=OutboxStatus.SENT.value, sent_at=ensure_utc(now),
                               last_error=None)
                       .execution_options(synchronize_session=False))

    def schedule_retry(self, message_id, at, error):
        self.s.execute(update(OutboxRow).where(OutboxRow.id == message_id)
                       .values(next_attempt_at=ensure_utc(at), last_error=error)
                       .execution_options(synchronize_session=False))

    def bury(self, message_id, error, now):
        row = self.s.get(OutboxRow, message_id)
        row.status, row.last_error = OutboxStatus.DEAD.value, error
        dead = self.s.scalars(select(DeadLetterRow).where(DeadLetterRow.outbox_id == message_id)).first()
        if dead is None:
            self.s.add(DeadLetterRow(outbox_id=message_id, event_type=row.event_type,
                                     payload=row.payload, attempts=row.attempts, last_error=error,
                                     audit_status="FAILED_MANUAL_AUDIT", created_at=ensure_utc(now)))
        else:  # a requeued message that failed again
            dead.attempts, dead.last_error, dead.audit_status = row.attempts, error, "FAILED_MANUAL_AUDIT"

    def requeue(self, message_id, now):
        """Manual audit step: a human re-drives a dead message (attempt counter restarts)."""
        res = self.s.execute(update(OutboxRow)
                             .where(OutboxRow.id == message_id, OutboxRow.status == OutboxStatus.DEAD.value)
                             .values(status=OutboxStatus.PENDING.value, attempts=0,
                                     next_attempt_at=ensure_utc(now))
                             .execution_options(synchronize_session=False))
        if res.rowcount == 1:
            self.s.execute(update(DeadLetterRow).where(DeadLetterRow.outbox_id == message_id)
                           .values(audit_status="REQUEUED")
                           .execution_options(synchronize_session=False))
        return res.rowcount == 1

    def list_dead(self):
        return [DeadLetter(id=r.id, outbox_id=r.outbox_id, event_type=r.event_type,
                           payload=json.loads(r.payload), attempts=r.attempts,
                           last_error=r.last_error, audit_status=r.audit_status,
                           created_at=ensure_utc(r.created_at))
                for r in self.s.scalars(select(DeadLetterRow).order_by(DeadLetterRow.id))]


class SqlAlchemyUnitOfWork:
    """One DB transaction. Not committed explicitly => rolled back on exit."""

    def __init__(self, session_factory: sessionmaker):
        self._session_factory = session_factory
        self._committed = False

    def __enter__(self):
        self.session = self._session_factory()
        self.users = SqlUserRepository(self.session)
        self.slots = SqlSlotRepository(self.session)
        self.appointments = SqlAppointmentRepository(self.session)
        self.idempotency = SqlIdempotencyRepository(self.session)
        self.ledger = SqlCreditLedgerRepository(self.session)
        self.outbox = SqlOutboxRepository(self.session)
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is not None or not self._committed:
                self.session.rollback()
        finally:
            self.session.close()

    def commit(self):
        self.session.commit()
        self._committed = True

    def ping(self):
        self.session.execute(text("SELECT 1"))
