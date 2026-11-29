"""LockInService - the ONE home of every business rule.

Request handlers (app/interface/routes.py) only translate HTTP <-> these methods.
Every method that touches the database runs inside a single unit of work
(= one DB transaction) and either commits fully or rolls back fully.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Callable

from app.context import current_correlation_id

from .exceptions import (
    AppointmentNotFound, BlockUnavailable, ForbiddenAccess, ServiceUnavailable, IdempotencyKeyRequired, IdempotencyKeyReused,
    InsufficientCredits, InvalidAppointmentState, InvalidCredentials, ScheduleConflict, SlotAlreadyBooked,
    SlotNotFound, TooLateToCancel, ValidationFailure,
)
from .models import (
    BOOKING_COST_CREDITS, MAX_BLOCK_COUNT, SLOT_MINUTES, Appointment, AppointmentReceipt, AppointmentStatus,
    AppointmentView, CreditReason, CreditTransaction, EventType, IdempotencyRecord, OutboxMessage,
    Role, SlotStatus, TutorSlot, User, ensure_utc, new_id, utcnow,
)
from .ports import UnitOfWork
from .security import verify_password

COURSE_CODE_RE = re.compile(r"^[A-Z]{2,5} \d{3}[A-Z]?$")  # e.g. "MATH 204"
MAX_LOCATION_LEN = 200
MAX_KEY_LEN = 128
MAX_HISTORY = 200


class LockInService:
    def __init__(self, uow_factory: Callable[[], UnitOfWork]):
        self._uow_factory = uow_factory

    # ---------------------------------------------------------------- health
    def check_ready(self) -> None:
        """Readiness: can we reach the database? (Liveness needs no check at all.)"""
        try:
            with self._uow_factory() as uow:
                uow.ping()
        except Exception as exc:
            raise ServiceUnavailable("Database is not reachable") from exc

    # ------------------------------------------------------------------ auth
    def authenticate(self, username: str, password: str) -> User:
        with self._uow_factory() as uow:
            user = uow.users.get_by_username(username.strip())
        # Same error for "no such user" and "wrong password" (no user enumeration).
        if user is None or not verify_password(password, user.password_hash):
            raise InvalidCredentials()
        return user

    def get_account(self, user_id: str) -> User:
        with self._uow_factory() as uow:
            user = uow.users.get(user_id)
        if user is None:
            raise ForbiddenAccess("Account no longer exists")
        return user

    # ----------------------------------------------------------------- slots
    def list_slots(self, course_code: str | None = None, location: str | None = None,
                   starts_after: datetime | None = None, starts_before: datetime | None = None,
                   tutor_id: str | None = None, status: str = "open",
                   now: datetime | None = None) -> list[TutorSlot]:
        if status not in ("open", "booked", "all"):
            raise ValidationFailure("status must be one of: open, booked, all")
        now = now or utcnow()
        if starts_after is not None:
            starts_after = ensure_utc(starts_after)
        if starts_before is not None:
            starts_before = ensure_utc(starts_before)
        if status == "open":  # never advertise slots that already started
            starts_after = max(starts_after, now) if starts_after else now
        code = course_code.strip().upper() if course_code else None
        with self._uow_factory() as uow:
            return uow.slots.list(code, location, starts_after, starts_before, tutor_id, status)

    def get_slot(self, slot_id: str) -> TutorSlot:
        with self._uow_factory() as uow:
            slot = uow.slots.get(slot_id)
        if slot is None or slot.status == SlotStatus.REMOVED:
            raise SlotNotFound()
        return slot

    def publish_slot(self, tutor_id: str, course_code: str, location: str,
                     start_time: datetime, now: datetime | None = None) -> TutorSlot:
        now = now or utcnow()
        with self._uow_factory() as uow:
            tutor = uow.users.get(tutor_id)
            if tutor is None or tutor.role != Role.TUTOR:
                raise ForbiddenAccess("Only tutors can publish slots")
            code = self._valid_course_code(course_code)
            loc = self._valid_location(location)
            start = ensure_utc(start_time)
            if start <= now:
                raise ValidationFailure("startTime must be in the future")
            self._check_schedule(uow, tutor_id, start, loc)
            slot = TutorSlot(id=new_id("s"), tutor_id=tutor_id, course_code=code, location=loc,
                             start_time=start, duration_minutes=SLOT_MINUTES,
                             tutor_name=tutor.display_name)
            uow.slots.add(slot)
            uow.commit()
        return slot

    def update_slot(self, tutor_id: str, slot_id: str, location: str | None = None,
                    start_time: datetime | None = None, now: datetime | None = None) -> TutorSlot:
        if location is None and start_time is None:
            raise ValidationFailure("Provide at least one of: location, startTime")
        now = now or utcnow()
        with self._uow_factory() as uow:
            slot = uow.slots.get(slot_id)
            if slot is None or slot.status == SlotStatus.REMOVED:
                raise SlotNotFound()
            slot.assert_owned_by(tutor_id)          # authorization, in the service
            if slot.status != SlotStatus.OPEN:
                raise SlotAlreadyBooked("A booked slot cannot be edited")
            changes: dict = {}
            if location is not None:
                changes["location"] = self._valid_location(location)
            if start_time is not None:
                start = ensure_utc(start_time)
                if start <= now:
                    raise ValidationFailure("startTime must be in the future")
                changes["start_time"] = start
            self._check_schedule(uow, tutor_id, changes.get("start_time", slot.start_time),
                                 changes.get("location", slot.location), ignore_id=slot.id)
            # Optimistic lock: fails (0 rows) if a student booked it since we read it.
            if not uow.slots.update_if_open(slot.id, slot.version, changes):
                raise SlotAlreadyBooked("Slot was booked or changed while you were editing")
            uow.commit()
            updated = uow.slots.get(slot_id)
        return updated  # type: ignore[return-value]

    def remove_slot(self, tutor_id: str, slot_id: str) -> None:
        with self._uow_factory() as uow:
            slot = uow.slots.get(slot_id)
            if slot is None or slot.status == SlotStatus.REMOVED:
                raise SlotNotFound()
            slot.assert_owned_by(tutor_id)
            if slot.status != SlotStatus.OPEN:
                raise SlotAlreadyBooked("A booked slot cannot be removed")
            if not uow.slots.remove_if_open(slot.id, slot.version):
                raise SlotAlreadyBooked("Slot was booked or changed while you were removing it")
            uow.commit()

    # ---------------------------------------------------------------- booking
    def book_slot(self, student_id: str, slot_id: str, idempotency_key: str | None,
                  claimed_student_id: str | None = None, block_count: int = 1,
                  now: datetime | None = None) -> AppointmentReceipt:
        key = self._valid_key(idempotency_key)
        if claimed_student_id is not None and claimed_student_id != student_id:
            raise ForbiddenAccess("studentId does not match the authenticated user")
        if not 1 <= block_count <= MAX_BLOCK_COUNT:
            raise ValidationFailure(f"blockCount must be between 1 and {MAX_BLOCK_COUNT}")
        # Unchanged for single bookings, so keys stored before blockCount existed still replay.
        operation = f"book:{slot_id}" if block_count == 1 else f"book:{slot_id}x{block_count}"
        try:
            return self._book(student_id, slot_id, key, operation, block_count, now or utcnow())
        except (SlotAlreadyBooked, BlockUnavailable):
            # Two retries of the SAME request racing: the loser should get the winner's answer.
            replay = self._find_replay(student_id, key, operation)
            if replay is not None:
                return replay
            raise

    def _book(self, student_id: str, slot_id: str, key: str, operation: str,
              block_count: int, now: datetime) -> AppointmentReceipt:
        with self._uow_factory() as uow:
            student = uow.users.get(student_id)
            if student is None or student.role != Role.STUDENT:
                raise ForbiddenAccess("Only students can book sessions")

            prior = self._replay_from(uow, student_id, key, operation)
            if prior is not None:
                return prior

            slot = uow.slots.get(slot_id)
            if slot is None or slot.status == SlotStatus.REMOVED:
                raise SlotNotFound()
            slot.assert_bookable(now)
            block = [slot] + self._following_slots(uow, slot, block_count - 1)
            cost = BOOKING_COST_CREDITS * len(block)
            if student.credits < cost:
                raise InsufficientCredits()

            # ---- THE CONTENDED RESOURCE (optimistic lock) ----
            # UPDATE tutor_slots SET status='booked', version=version+1
            #  WHERE id=? AND version=? AND status='open'
            # For a block, EVERY slot must be won; losing any one rolls back all of them.
            for s in block:
                if not uow.slots.reserve(s.id, s.version):
                    raise SlotAlreadyBooked()   # zero rows -> we lost the race -> rollback
            if not uow.users.debit_credits(student_id, cost):
                raise InsufficientCredits()  # rollback also un-reserves the slots

            appointments = []
            for s in block:
                appointment = Appointment(id=new_id("a"), slot_id=s.id, student_id=student_id)
                uow.appointments.add(appointment)
                appointments.append(appointment)
                self._record(uow, student_id, -BOOKING_COST_CREDITS, CreditReason.HOLD, appointment.id)
                # Foreign call is NOT made here: we only record the intent (transactional outbox).
                uow.outbox.add(OutboxMessage.for_appointment(
                    EventType.SESSION_BOOKED, appointment, s, current_correlation_id()))
            first = appointments[0]
            receipt = AppointmentReceipt(
                appointment_id=first.id, slot_id=slot.id, student_id=student_id,
                status=first.status.value, course_code=slot.course_code,
                appointment_ids=[a.id for a in appointments], slot_ids=[s.id for s in block])
            uow.idempotency.add(IdempotencyRecord(
                user_id=student_id, idempotency_key=key, operation=operation,
                status_code=201, response_json=receipt.to_json()))
            uow.commit()  # booking + debit + idempotency record: all or nothing
            return receipt

    @staticmethod
    def _following_slots(uow: UnitOfWork, first: TutorSlot, count: int) -> list[TutorSlot]:
        """The `count` slots right after `first`: same tutor, course and location, starting
        exactly 15, 30, 45 minutes later, all open. Otherwise BlockUnavailable (409)."""
        if count == 0:
            return []
        step = timedelta(minutes=first.duration_minutes)
        candidates = uow.slots.list(first.course_code, None, first.start_time,
                                    first.start_time + step * (count + 1), first.tutor_id, "all")
        by_start = {s.start_time: s for s in candidates if s.location == first.location}
        block = []
        for k in range(1, count + 1):
            s = by_start.get(first.start_time + step * k)
            if s is None or s.status != SlotStatus.OPEN:
                raise BlockUnavailable(f"The {count + 1} slots starting at this one are not all "
                                       "open, contiguous, and with the same tutor, course and room")
            block.append(s)
        return block

    # ------------------------------------------------------------ cancellation
    def cancel_appointment(self, user_id: str, appointment_id: str,
                           now: datetime | None = None) -> AppointmentReceipt:
        now = now or utcnow()
        with self._uow_factory() as uow:
            appointment = uow.appointments.get(appointment_id)
            if appointment is None:
                raise AppointmentNotFound()
            appointment.assert_owned_by(user_id)        # IDOR defence (403)
            appointment.assert_confirmed()
            slot = uow.slots.get(appointment.slot_id)
            if slot is None:
                raise SlotNotFound()
            if slot.inside_cancellation_window(now):    # 24-hour rule (409)
                raise TooLateToCancel()
            if not uow.appointments.set_status_if(
                    appointment.id, AppointmentStatus.CONFIRMED.value,
                    AppointmentStatus.CANCELLED.value):
                raise InvalidAppointmentState("Appointment was changed by another request")
            uow.slots.release(slot.id)                  # slot is bookable again
            uow.users.credit(user_id, BOOKING_COST_CREDITS, 0.0)  # refund
            self._record(uow, user_id, BOOKING_COST_CREDITS, CreditReason.REFUND, appointment.id)
            uow.outbox.add(OutboxMessage.for_appointment(
                EventType.SESSION_CANCELLED, appointment, slot, current_correlation_id()))
            uow.commit()
            return AppointmentReceipt(
                appointment_id=appointment.id, slot_id=slot.id, student_id=user_id,
                status=AppointmentStatus.CANCELLED.value, course_code=slot.course_code)

    # -------------------------------------------------------------- completion
    def complete_appointment(self, tutor_id: str, appointment_id: str,
                             idempotency_key: str | None) -> AppointmentReceipt:
        key = self._valid_key(idempotency_key)
        operation = f"complete:{appointment_id}"
        with self._uow_factory() as uow:
            tutor = uow.users.get(tutor_id)
            if tutor is None or tutor.role != Role.TUTOR:
                raise ForbiddenAccess("Only tutors can complete sessions")
            prior = self._replay_from(uow, tutor_id, key, operation)
            if prior is not None:
                return prior
            appointment = uow.appointments.get(appointment_id)
            if appointment is None:
                raise AppointmentNotFound()
            slot = uow.slots.get(appointment.slot_id)
            if slot is None:
                raise SlotNotFound()
            slot.assert_owned_by(tutor_id)              # only the session's own tutor
            appointment.assert_confirmed()
            if not uow.appointments.set_status_if(
                    appointment.id, AppointmentStatus.CONFIRMED.value,
                    AppointmentStatus.COMPLETED.value):
                raise InvalidAppointmentState("Appointment was changed by another request")
            uow.users.credit(tutor_id, BOOKING_COST_CREDITS, slot.duration_minutes / 60)
            self._record(uow, tutor_id, BOOKING_COST_CREDITS, CreditReason.RELEASE, appointment.id)
            receipt = AppointmentReceipt(
                appointment_id=appointment.id, slot_id=slot.id,
                student_id=appointment.student_id,
                status=AppointmentStatus.COMPLETED.value, course_code=slot.course_code)
            uow.idempotency.add(IdempotencyRecord(
                user_id=tutor_id, idempotency_key=key, operation=operation,
                status_code=200, response_json=receipt.to_json()))
            uow.commit()
            return receipt

    # ---------------------------------------------------------------- listings
    def list_my_appointments(self, user_id: str) -> list[AppointmentView]:
        with self._uow_factory() as uow:
            user = uow.users.get(user_id)
            if user is None:
                raise ForbiddenAccess("Account no longer exists")
            if user.role == Role.TUTOR:
                return uow.appointments.list_for_tutor(user_id)
            return uow.appointments.list_for_student(user_id)

    def get_credit_history(self, user_id: str, limit: int = 50) -> list[CreditTransaction]:
        """The caller's own ledger, newest first. No user id parameter = nothing to tamper with."""
        if not 1 <= limit <= MAX_HISTORY:
            raise ValidationFailure(f"limit must be between 1 and {MAX_HISTORY}")
        with self._uow_factory() as uow:
            if uow.users.get(user_id) is None:
                raise ForbiddenAccess("Account no longer exists")
            return uow.ledger.list_for_user(user_id, limit)

    # ----------------------------------------------------------------- helpers
    @staticmethod
    def _check_schedule(uow: UnitOfWork, tutor_id: str, start: datetime, location: str,
                        ignore_id: str | None = None) -> None:
        """A tutor's schedule rules (one tutor cannot be in two places at once):
        1. no two slots overlap (starts less than 15 min apart);
        2. a slot that follows another with less than a 15-min break must be in the SAME room
           (course may differ);
        3. at most 4 slots (1 hour) in a row without a 15-min break.
        Slots of any status except removed count."""
        start, step = ensure_utc(start), timedelta(minutes=SLOT_MINUTES)
        window = step * 2 * MAX_BLOCK_COUNT
        others = [s for s in uow.slots.for_tutor_between(tutor_id, start - window, start + window)
                  if s.id != ignore_id]
        for other in others:
            gap = abs(ensure_utc(other.start_time) - start)
            if gap < step:
                raise ScheduleConflict("You already have a slot at this time")
            if gap < 2 * step and other.location != location:
                raise ScheduleConflict(
                    "Back-to-back slots must be in the same room; leave a 15-minute break to change rooms")
        # Rule 3: walk outwards from the new slot while the next one follows without a break.
        times = sorted([ensure_utc(s.start_time) for s in others] + [start])
        i = j = times.index(start)
        while i > 0 and times[i] - times[i - 1] < 2 * step:
            i -= 1
        while j < len(times) - 1 and times[j + 1] - times[j] < 2 * step:
            j += 1
        if j - i + 1 > MAX_BLOCK_COUNT:
            raise ScheduleConflict(
                f"At most {MAX_BLOCK_COUNT} slots (1 hour) in a row; leave a 15-minute break")

    @staticmethod
    def _record(uow: UnitOfWork, user_id: str, amount: int, reason: CreditReason,
                appointment_id: str | None) -> None:
        """Ledger row for a balance change that ALREADY happened in this transaction.
        Same transaction => if anything later fails, the row rolls back with the change."""
        uow.ledger.add(CreditTransaction(
            user_id=user_id, amount=amount, reason=reason, appointment_id=appointment_id,
            balance_after=uow.users.balance(user_id)))

    @staticmethod
    def _valid_key(key: str | None) -> str:
        if key is None or not key.strip():
            raise IdempotencyKeyRequired()
        key = key.strip()
        if len(key) > MAX_KEY_LEN:
            raise ValidationFailure(f"Idempotency-Key must be at most {MAX_KEY_LEN} characters")
        return key

    @staticmethod
    def _valid_course_code(code: str) -> str:
        code = (code or "").strip().upper()
        if not COURSE_CODE_RE.match(code):
            raise ValidationFailure("courseCode must look like 'MATH 204'")
        return code

    @staticmethod
    def _valid_location(location: str) -> str:
        loc = (location or "").strip()
        if not loc or len(loc) > MAX_LOCATION_LEN:
            raise ValidationFailure(f"location is required (max {MAX_LOCATION_LEN} characters)")
        return loc

    @staticmethod
    def _replay_from(uow: UnitOfWork, user_id: str, key: str,
                     operation: str) -> AppointmentReceipt | None:
        record = uow.idempotency.get(user_id, key)
        if record is None:
            return None
        if record.operation != operation:
            raise IdempotencyKeyReused()
        return AppointmentReceipt.from_json(record.response_json, replayed=True)

    def _find_replay(self, user_id: str, key: str, operation: str) -> AppointmentReceipt | None:
        with self._uow_factory() as uow:
            return self._replay_from(uow, user_id, key, operation)
