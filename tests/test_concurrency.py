"""The race, reproduced in-process against the real service + database (no HTTP)."""
import threading
from datetime import datetime, timedelta, timezone

from app.domain.exceptions import SlotAlreadyBooked
from app.domain.models import SlotStatus


_NEXT = [timedelta(days=4)]


def _fresh_slot(service):
    _NEXT[0] += timedelta(hours=1)   # a tutor cannot have overlapping slots
    return service.publish_slot("u_tutor_1", "MATH 204", "Race room",
                                datetime.now(timezone.utc) + _NEXT[0])


def test_ten_students_one_slot_exactly_one_wins(service):
    slot = _fresh_slot(service)
    students = [f"u_student_{c}" for c in "abcdefghij"]
    barrier = threading.Barrier(len(students))
    wins, losses, other = [], [], []

    def go(uid):
        barrier.wait()
        try:
            wins.append(service.book_slot(uid, slot.id, f"key-{uid}-{slot.id}"))
        except SlotAlreadyBooked:
            losses.append(uid)
        except Exception as exc:  # pragma: no cover
            other.append(exc)

    threads = [threading.Thread(target=go, args=(u,)) for u in students]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert not other, other
    assert len(wins) == 1 and len(losses) == 9
    final = service.get_slot(slot.id)
    assert final.status == SlotStatus.BOOKED and final.version == 2


def test_same_key_retry_storm_yields_one_booking(service):
    slot = _fresh_slot(service)
    barrier = threading.Barrier(6)
    receipts = []

    def go():
        barrier.wait()
        receipts.append(service.book_slot("u_student_d", slot.id, "storm-" + slot.id))

    threads = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len({r.appointment_id for r in receipts}) == 1     # everyone got the SAME answer
    assert sum(1 for r in receipts if not r.replayed) == 1     # exactly one real booking
