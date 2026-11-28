"""Credit ledger: every balance change leaves exactly one append-only row."""
import uuid
from datetime import timedelta

from tests.conftest import _login
from tests.test_api import BOOK_KEY, book, new_slot


def history(client, tokens, who, **params):
    r = client.get("/users/me/credits/history", headers=tokens[who], params=params)
    assert r.status_code == 200, r.text
    return r.json()


def balance(client, tokens, who):
    return client.get("/users/me/credits", headers=tokens[who]).json()["credits"]


def test_history_requires_token(client):
    assert client.get("/users/me/credits/history").status_code == 401


def test_seeded_history_for_student_a(client, tokens):
    rows = history(client, tokens, "student_a")
    reasons = [r["reason"] for r in reversed(rows)]  # oldest first
    assert reasons[:3] == ["allocation", "hold", "hold"]
    assert rows[-1]["amount"] == 10 and rows[-1]["balanceAfter"] == 10


def test_booking_writes_one_hold_and_replay_writes_none(client, tokens):
    slot = new_slot(client, tokens)
    key = {"Idempotency-Key": "ledger-" + uuid.uuid4().hex}
    before = len(history(client, tokens, "student_b", limit=200))
    appt = book(client, tokens, "student_b", slot, key).json()
    book(client, tokens, "student_b", slot, key)  # replay
    rows = history(client, tokens, "student_b", limit=200)
    assert len(rows) == before + 1
    top = rows[0]
    assert top["reason"] == "hold" and top["amount"] == -1
    assert top["appointmentId"] == appt["appointmentId"]
    assert top["balanceAfter"] == balance(client, tokens, "student_b")


def test_cancel_writes_refund(client, tokens):
    slot = new_slot(client, tokens)
    aid = book(client, tokens, "student_c", slot).json()["appointmentId"]
    assert client.delete(f"/appointments/{aid}", headers=tokens["student_c"]).status_code == 200
    top = history(client, tokens, "student_c")[0]
    assert top["reason"] == "refund" and top["amount"] == 1 and top["appointmentId"] == aid
    assert top["balanceAfter"] == balance(client, tokens, "student_c")


def test_complete_writes_one_release_for_tutor(client, tokens):
    slot = new_slot(client, tokens, tutor="tutor_2")
    aid = book(client, tokens, "student_b", slot).json()["appointmentId"]
    before = len(history(client, tokens, "tutor_2", limit=200))
    key = {"Idempotency-Key": "ledger-done-" + uuid.uuid4().hex}
    for _ in range(2):  # second call is a replay
        assert client.post(f"/appointments/{aid}/complete",
                           headers={**tokens["tutor_2"], **key}).status_code == 200
    rows = history(client, tokens, "tutor_2", limit=200)
    assert len(rows) == before + 1
    assert rows[0]["reason"] == "release" and rows[0]["amount"] == 1


def test_failed_booking_writes_nothing(client, tokens):
    slot = new_slot(client, tokens)
    assert book(client, tokens, "student_b", slot).status_code == 201
    before = history(client, tokens, "student_c", limit=200)
    assert book(client, tokens, "student_c", slot).status_code == 409   # conflict -> rollback
    assert history(client, tokens, "student_c", limit=200) == before


def test_history_never_shows_other_users_rows(client, tokens):
    mine = history(client, tokens, "student_b", limit=200)
    ids_a = {r["id"] for r in history(client, tokens, "student_a", limit=200)}
    assert not ids_a & {r["id"] for r in mine}


def test_history_limit_validation(client, tokens):
    r = client.get("/users/me/credits/history", headers=tokens["student_a"], params={"limit": 0})
    assert r.status_code == 422
    assert len(history(client, tokens, "student_a", limit=1)) == 1


def test_insufficient_credits_writes_nothing(client, tokens, service):
    # student_j spends every remaining credit, then the next booking fails with no ledger row.
    tok = {"student_j": _login(client, "student_j")}
    for i in range(balance(client, tok, "student_j")):
        slot = new_slot(client, tokens, delta=timedelta(days=8, minutes=15 * i))
        assert book(client, tok, "student_j", slot).status_code == 201
    slot = new_slot(client, tokens, delta=timedelta(days=9))
    before = service.get_credit_history("u_student_j", 200)
    r = book(client, tok, "student_j", slot, BOOK_KEY())
    assert r.status_code == 409 and r.json()["code"] == "insufficient_credits"
    assert service.get_credit_history("u_student_j", 200) == before
