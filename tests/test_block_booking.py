"""v1.1 backward-compatible change: optional blockCount on booking."""
import threading
import uuid
from datetime import datetime, timedelta, timezone

from app.domain.exceptions import BlockUnavailable, SlotAlreadyBooked
from tests.conftest import _login
from tests.test_api import BOOK_KEY

_START = [datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) + timedelta(days=20)]


def run_of_slots(client, tokens, n, room="Block room", gap_after=None):
    """n contiguous 15-minute slots by tutor_1 (optionally a 15-min gap after index gap_after)."""
    _START[0] += timedelta(hours=3)   # each run gets its own time window
    slots, t = [], _START[0]
    for i in range(n):
        r = client.post("/slots", headers=tokens["tutor_1"], json={
            "courseCode": "MATH 205", "location": room,
            "startTime": t.isoformat().replace("+00:00", "Z")})
        assert r.status_code == 201, r.text
        slots.append(r.json())
        t += timedelta(minutes=30 if gap_after == i else 15)
    return slots


def student(client, name):
    return _login(client, name)


def book_block(client, who, slot, n, key=None):
    body = {} if n is None else {"blockCount": n}
    return client.post(f"/slots/{slot['id']}/appointments",
                       headers={**who, **(key or BOOK_KEY())}, json=body)


def test_old_client_response_is_unchanged_plus_new_fields(client, tokens):
    slots = run_of_slots(client, tokens, 1)
    r = book_block(client, student(client, "student_d"), slots[0], None)   # v1.0 request shape
    body = r.json()
    assert r.status_code == 201
    assert {"appointmentId", "slotId", "status", "course"} <= body.keys()   # v1.0 fields kept
    assert body["blockCount"] == 1 and body["appointmentIds"] == [body["appointmentId"]]


def test_block_of_three_books_contiguous_slots_and_charges_three(client, tokens):
    slots = run_of_slots(client, tokens, 3)
    who = student(client, "student_d")
    before = client.get("/users/me/credits", headers=who).json()["credits"]
    r = book_block(client, who, slots[0], 3)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["blockCount"] == 3 and body["slotIds"] == [s["id"] for s in slots]
    assert len(set(body["appointmentIds"])) == 3
    assert client.get("/users/me/credits", headers=who).json()["credits"] == before - 3
    assert all(client.get(f"/slots/{s['id']}").json()["status"] == "booked" for s in slots)


def test_gap_or_too_short_run_is_409_and_nothing_is_reserved(client, tokens):
    slots = run_of_slots(client, tokens, 3, gap_after=0)
    r = book_block(client, student(client, "student_e"), slots[0], 2)
    assert r.status_code == 409 and r.json()["code"] == "block_unavailable"
    assert client.get(f"/slots/{slots[0]['id']}").json()["status"] == "open"


def test_partially_booked_block_rolls_back_entirely(client, tokens):
    slots = run_of_slots(client, tokens, 3)
    assert book_block(client, student(client, "student_f"), slots[2], 1).status_code == 201
    r = book_block(client, student(client, "student_e"), slots[0], 3)
    assert r.status_code == 409
    assert [client.get(f"/slots/{s['id']}").json()["status"] for s in slots] == ["open", "open", "booked"]


def test_different_room_breaks_the_block(client, tokens):
    a = run_of_slots(client, tokens, 1, room="Room A")[0]
    t = datetime.fromisoformat(a["startTime"].replace("Z", "+00:00")) + timedelta(minutes=15)
    r = client.post("/slots", headers=tokens["tutor_1"], json={
        "courseCode": "MATH 205", "location": "Room B", "startTime": t.isoformat().replace("+00:00", "Z")})
    assert r.status_code == 409 and r.json()["code"] == "schedule_conflict"   # needs a 15-min break
    assert book_block(client, student(client, "student_e"), a, 2).json()["code"] == "block_unavailable"


def test_block_count_out_of_range_is_422(client, tokens):
    slots = run_of_slots(client, tokens, 1)
    who = student(client, "student_e")
    assert book_block(client, who, slots[0], 5).status_code == 422
    assert book_block(client, who, slots[0], 0).status_code == 422


def test_block_replay_and_key_reuse(client, tokens):
    slots = run_of_slots(client, tokens, 2)
    who = student(client, "student_g")
    key = {"Idempotency-Key": "block-" + uuid.uuid4().hex}
    first = book_block(client, who, slots[0], 2, key)
    again = book_block(client, who, slots[0], 2, key)
    assert first.json() == again.json() and again.headers["Idempotent-Replayed"] == "true"
    assert book_block(client, who, slots[0], 1, key).json()["code"] == "idempotency_key_reused"


def test_overlapping_blocks_race_exactly_one_wins(client, tokens, service):
    slots = run_of_slots(client, tokens, 3)
    barrier = threading.Barrier(2)
    outcome = {}

    def go(uid, first, n):
        barrier.wait()
        try:
            service.book_slot(uid, first["id"], uuid.uuid4().hex, block_count=n)
            outcome[uid] = "won"
        except (SlotAlreadyBooked, BlockUnavailable):
            outcome[uid] = "lost"

    t1 = threading.Thread(target=go, args=("u_student_h", slots[0], 2))   # slots 0-1
    t2 = threading.Thread(target=go, args=("u_student_i", slots[1], 2))   # slots 1-2 (overlap)
    t1.start(), t2.start(), t1.join(), t2.join()
    assert sorted(outcome.values()) == ["lost", "won"]
    statuses = [client.get(f"/slots/{s['id']}").json()["status"] for s in slots]
    assert statuses.count("booked") == 2   # one whole block, never a mix of both
