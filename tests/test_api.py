import base64
import json
import uuid
from datetime import datetime, timedelta, timezone

import jwt


def BOOK_KEY():
    return {"Idempotency-Key": str(uuid.uuid4())}


def iso(delta):
    return (datetime.now(timezone.utc) + delta).replace(microsecond=0).isoformat().replace("+00:00", "Z")


_NEXT = [timedelta(days=10)]


def new_slot(client, tokens, tutor="tutor_1", delta=None, course="COMP 232"):
    if delta is None:  # each slot gets its own hour: a tutor cannot have overlapping slots
        _NEXT[0] += timedelta(hours=1)
        delta = _NEXT[0]
    r = client.post("/slots", headers=tokens[tutor],
                    json={"courseCode": course, "location": "Test room", "startTime": iso(delta)})
    assert r.status_code == 201, r.text
    return r.json()


def book(client, tokens, who, slot, headers=None, body=None):
    return client.post(f"/slots/{slot['id']}/appointments",
                       headers={**tokens[who], **(headers or BOOK_KEY())}, json=body or {})


# ---------------------------------------------------------------- auth
def test_login_bad_password(client):
    r = client.post("/auth/login", json={"username": "student_a", "password": "nope"})
    assert r.status_code == 401 and r.json()["code"] == "invalid_credentials"
    assert r.headers["content-type"].startswith("application/problem+json")


def test_no_token_is_401(client):
    assert client.get("/users/me/credits").status_code == 401


def test_forged_token_is_401(client):
    forged = jwt.encode({"sub": "u_student_a", "exp": 9999999999}, "attacker-secret-attacker-secret-0123456789", "HS256")
    assert client.get("/users/me/credits", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_alg_none_token_is_401(client):
    def b64(d):
        return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    token = f"{b64({'alg': 'none', 'typ': 'JWT'})}.{b64({'sub': 'u_student_a', 'exp': 9999999999})}."
    assert client.get("/users/me/credits", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_bad_input_is_422_not_500(client, tokens):
    r = client.post("/slots", headers=tokens["tutor_1"], json={"courseCode": "x", "evil": 1})
    assert r.status_code == 422 and "Traceback" not in r.text
    r = client.post("/slots", headers=tokens["tutor_1"],
                    json={"courseCode": "bad code", "location": "x", "startTime": iso(timedelta(days=2))})
    assert r.status_code == 422 and r.json()["code"] == "validation_error"


# ------------------------------------------------------------- booking
def test_book_happy_path_and_credits(client, tokens):
    slot = new_slot(client, tokens)
    before = client.get("/users/me/credits", headers=tokens["student_b"]).json()["credits"]
    r = book(client, tokens, "student_b", slot)
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "confirmed" and body["slotId"] == slot["id"] and body["course"] == "COMP 232"
    assert client.get("/users/me/credits", headers=tokens["student_b"]).json()["credits"] == before - 1
    assert client.get(f"/slots/{slot['id']}").json()["version"] == 2


def test_idempotent_replay_returns_same_response_and_charges_once(client, tokens):
    slot = new_slot(client, tokens)
    key = {"Idempotency-Key": "replay-" + uuid.uuid4().hex}
    before = client.get("/users/me/credits", headers=tokens["student_c"]).json()["credits"]
    first = book(client, tokens, "student_c", slot, key)
    second = book(client, tokens, "student_c", slot, key)
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    assert second.headers.get("Idempotent-Replayed") == "true"
    assert "Idempotent-Replayed" not in first.headers
    assert client.get("/users/me/credits", headers=tokens["student_c"]).json()["credits"] == before - 1


def test_same_key_different_slot_is_rejected(client, tokens):
    s1, s2 = new_slot(client, tokens), new_slot(client, tokens)
    key = {"Idempotency-Key": "reuse-" + uuid.uuid4().hex}
    assert book(client, tokens, "student_b", s1, key).status_code == 201
    r = book(client, tokens, "student_b", s2, key)
    assert r.status_code == 422 and r.json()["code"] == "idempotency_key_reused"


def test_missing_idempotency_key_is_400(client, tokens):
    slot = new_slot(client, tokens)
    r = client.post(f"/slots/{slot['id']}/appointments", headers=tokens["student_b"], json={})
    assert r.status_code == 400 and r.json()["code"] == "idempotency_key_required"


def test_second_student_gets_409(client, tokens):
    slot = new_slot(client, tokens)
    assert book(client, tokens, "student_b", slot).status_code == 201
    r = book(client, tokens, "student_c", slot)
    assert r.status_code == 409 and r.json()["code"] == "slot_already_booked"


def test_body_student_id_must_match_token(client, tokens):
    slot = new_slot(client, tokens)
    assert book(client, tokens, "student_b", slot, body={"studentId": "u_student_a"}).status_code == 403


def test_tutor_cannot_book(client, tokens):
    slot = new_slot(client, tokens)
    assert book(client, tokens, "tutor_2", slot).status_code == 403


# ------------------------------------------------------- IDOR + cancel rule
def test_idor_student_cannot_cancel_someone_elses_appointment(client, tokens):
    r = client.delete("/appointments/a_demo_1", headers=tokens["student_b"])
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    mine = client.get("/users/me/appointments", headers=tokens["student_a"]).json()
    assert any(a["appointmentId"] == "a_demo_1" and a["status"] == "confirmed" for a in mine)


def test_cancel_within_24h_is_409(client, tokens):
    r = client.delete("/appointments/a_demo_soon", headers=tokens["student_a"])
    assert r.status_code == 409 and r.json()["code"] == "too_late_to_cancel"


def test_cancel_early_refunds_and_reopens_slot(client, tokens):
    slot = new_slot(client, tokens)
    appt = book(client, tokens, "student_b", slot).json()
    before = client.get("/users/me/credits", headers=tokens["student_b"]).json()["credits"]
    r = client.delete(f"/appointments/{appt['appointmentId']}", headers=tokens["student_b"])
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert client.get("/users/me/credits", headers=tokens["student_b"]).json()["credits"] == before + 1
    reopened = client.get(f"/slots/{slot['id']}").json()
    assert reopened["status"] == "open" and reopened["version"] == 3
    assert client.delete(f"/appointments/{appt['appointmentId']}", headers=tokens["student_b"]).status_code == 409
    assert book(client, tokens, "student_c", slot).status_code == 201


# --------------------------------------------------------- tutor operations
def test_student_cannot_publish_slot(client, tokens):
    r = client.post("/slots", headers=tokens["student_a"],
                    json={"courseCode": "MATH 204", "location": "x", "startTime": iso(timedelta(days=2))})
    assert r.status_code == 403


def test_tutor_cannot_touch_another_tutors_slot(client, tokens):
    slot = new_slot(client, tokens, tutor="tutor_1")
    assert client.patch(f"/slots/{slot['id']}", headers=tokens["tutor_2"], json={"location": "hijack"}).status_code == 403
    assert client.delete(f"/slots/{slot['id']}", headers=tokens["tutor_2"]).status_code == 403


def test_tutor_cannot_edit_or_delete_booked_slot(client, tokens):
    slot = new_slot(client, tokens)
    book(client, tokens, "student_b", slot)
    r = client.patch(f"/slots/{slot['id']}", headers=tokens["tutor_1"], json={"location": "new"})
    assert r.status_code == 409 and r.json()["code"] == "slot_already_booked"
    assert client.delete(f"/slots/{slot['id']}", headers=tokens["tutor_1"]).status_code == 409


def test_tutor_edit_and_delete_open_slot(client, tokens):
    slot = new_slot(client, tokens)
    r = client.patch(f"/slots/{slot['id']}", headers=tokens["tutor_1"], json={"location": "Room 9"})
    assert r.status_code == 200 and r.json()["location"] == "Room 9" and r.json()["version"] == 2
    assert client.delete(f"/slots/{slot['id']}", headers=tokens["tutor_1"]).status_code == 204
    assert client.get(f"/slots/{slot['id']}").status_code == 404


def test_complete_transfers_credit_and_hours_once(client, tokens):
    slot = new_slot(client, tokens, tutor="tutor_2")
    aid = book(client, tokens, "student_b", slot).json()["appointmentId"]
    assert client.post(f"/appointments/{aid}/complete", headers={**tokens["student_b"], **BOOK_KEY()}).status_code == 403
    assert client.post(f"/appointments/{aid}/complete", headers={**tokens["tutor_1"], **BOOK_KEY()}).status_code == 403
    before = client.get("/users/me/credits", headers=tokens["tutor_2"]).json()
    key = {"Idempotency-Key": "complete-" + uuid.uuid4().hex}
    r1 = client.post(f"/appointments/{aid}/complete", headers={**tokens["tutor_2"], **key})
    r2 = client.post(f"/appointments/{aid}/complete", headers={**tokens["tutor_2"], **key})
    assert r1.status_code == r2.status_code == 200 and r1.json() == r2.json()
    after = client.get("/users/me/credits", headers=tokens["tutor_2"]).json()
    assert after["credits"] == before["credits"] + 1
    assert after["hoursEarned"] == before["hoursEarned"] + 0.25
    assert client.post(f"/appointments/{aid}/complete", headers={**tokens["tutor_2"], **BOOK_KEY()}).status_code == 409


def test_unknown_route_returns_problem_json(client):
    r = client.get("/nope")
    assert r.status_code == 404 and r.headers["content-type"].startswith("application/problem+json")
