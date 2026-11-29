"""A tutor's schedule rules (LockInService._check_schedule):
no overlap; back-to-back only in the same room; at most 4 slots (1 hour) in a row."""
from datetime import datetime, timedelta, timezone

_BASE = [datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) + timedelta(days=60)]


def window():
    """A fresh, empty 6-hour window for each test."""
    _BASE[0] += timedelta(hours=6)
    return _BASE[0]


def publish(client, tokens, start, minutes=0, room="Room 1", course="MATH 204", tutor="tutor_2"):
    t = (start + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")
    return client.post("/slots", headers=tokens[tutor],
                       json={"courseCode": course, "location": room, "startTime": t})


def conflict(r):
    return r.status_code == 409 and r.json()["code"] == "schedule_conflict"


def test_same_or_overlapping_time_is_rejected(client, tokens):
    t = window()
    assert publish(client, tokens, t).status_code == 201
    assert conflict(publish(client, tokens, t, room="Room 2"))
    assert conflict(publish(client, tokens, t, minutes=5))


def test_back_to_back_same_room_any_course_is_allowed(client, tokens):
    t = window()
    assert publish(client, tokens, t).status_code == 201
    assert publish(client, tokens, t, minutes=15, course="COMP 232").status_code == 201


def test_room_change_needs_a_15_minute_break(client, tokens):
    t = window()
    assert publish(client, tokens, t).status_code == 201
    assert conflict(publish(client, tokens, t, minutes=15, room="Room 2"))
    assert conflict(publish(client, tokens, t, minutes=-15, room="Room 2"))
    assert publish(client, tokens, t, minutes=30, room="Room 2").status_code == 201


def test_at_most_four_in_a_row(client, tokens):
    t = window()
    for m in (0, 15, 30, 45):
        assert publish(client, tokens, t, minutes=m).status_code == 201
    assert conflict(publish(client, tokens, t, minutes=60))     # 5th after
    assert conflict(publish(client, tokens, t, minutes=-15))    # 5th before
    assert publish(client, tokens, t, minutes=75).status_code == 201   # after a 15-min break


def test_joining_two_runs_counts_the_whole_run(client, tokens):
    t = window()
    for m in (0, 15, 45, 60):
        assert publish(client, tokens, t, minutes=m).status_code == 201
    assert conflict(publish(client, tokens, t, minutes=30))     # would make 5 in a row


def test_removed_slot_frees_the_time_and_other_tutors_are_independent(client, tokens):
    t = window()
    first = publish(client, tokens, t).json()
    assert publish(client, tokens, t, tutor="tutor_1").status_code == 201
    assert client.delete(f"/slots/{first['id']}", headers=tokens["tutor_2"]).status_code == 204
    assert publish(client, tokens, t).status_code == 201


def test_edit_follows_the_same_rules(client, tokens):
    t = window()
    a = publish(client, tokens, t).json()
    b = publish(client, tokens, t, minutes=15).json()
    later = (t + timedelta(hours=2)).isoformat().replace("+00:00", "Z")
    # changing b's room would put two rooms back to back
    assert conflict(client.patch(f"/slots/{b['id']}", headers=tokens["tutor_2"], json={"location": "Room 2"}))
    # moving b onto a
    assert conflict(client.patch(f"/slots/{b['id']}", headers=tokens["tutor_2"], json={"startTime": a["startTime"]}))
    # moving b away, then changing its room, is fine
    assert client.patch(f"/slots/{b['id']}", headers=tokens["tutor_2"], json={"startTime": later}).status_code == 200
    assert client.patch(f"/slots/{b['id']}", headers=tokens["tutor_2"], json={"location": "Room 2"}).status_code == 200
