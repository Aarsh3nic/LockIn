"""Transactional outbox + relay + foreign-service failure handling."""
from datetime import timedelta

import pytest
import requests
from fastapi.testclient import TestClient

from app.data.notifier import HttpNotifier
from app.data.repositories import SqlAlchemyUnitOfWork
from app.domain.exceptions import NotificationError
from app.domain.models import OutboxStatus, utcnow
from app.domain.relay import OutboxRelay
from mock_notifier.app import app as mock_app
from tests.conftest import _login
from tests.test_api import BOOK_KEY, new_slot

_BOOKERS = ["student_e", "student_f", "student_g", "student_h", "student_i"]
_tokens: dict = {}
_turn = [0]


def booked(client, slot):
    """Book `slot` as the next student in rotation (spreads credit use) -> appointment id."""
    for _ in range(len(_BOOKERS)):
        who = _BOOKERS[_turn[0] % len(_BOOKERS)]
        _turn[0] += 1
        if who not in _tokens:
            _tokens[who] = _login(client, who)
        r = client.post(f"/slots/{slot['id']}/appointments", headers={**_tokens[who], **BOOK_KEY()})
        if r.status_code == 201:
            return r.json()["appointmentId"], _tokens[who]
    raise AssertionError(r.text)


class FakeNotifier:
    """Scripted foreign service: pops one outcome per call ('ok', 'transient', 'permanent')."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def send(self, event_type, payload, idempotency_key, correlation_id):
        self.calls.append(idempotency_key)
        outcome = self.outcomes.pop(0) if self.outcomes else "ok"
        if outcome == "transient":
            raise NotificationError("HTTP 503")
        if outcome == "permanent":
            raise NotificationError("HTTP 400", permanent=True)


class Clock:
    """Controllable time, a few seconds ahead so messages written 'now' are already due."""

    def __init__(self):
        self.now = utcnow() + timedelta(seconds=5)

    def __call__(self):
        return self.now


@pytest.fixture
def uow_factory(service):
    return service._uow_factory


def drain(uow_factory, notifier, clock):
    """Deliver everything currently pending (from earlier tests) so each test starts clean."""
    relay = OutboxRelay(uow_factory, notifier, clock=clock)
    while relay.run_once(limit=200).sent:
        pass


def message_for(uow_factory, appointment_id, event="SESSION_BOOKED"):
    with uow_factory() as uow:
        from app.data.orm import OutboxRow
        from sqlalchemy import select
        row = uow.session.scalars(select(OutboxRow).where(
            OutboxRow.aggregate_id == appointment_id, OutboxRow.event_type == event)).first()
        return uow.outbox.get(row.id) if row else None


def test_booking_writes_outbox_row_in_same_transaction(client, tokens, uow_factory):
    slot = new_slot(client, tokens)
    aid, who = booked(client, slot)
    msg = message_for(uow_factory, aid)
    assert msg is not None and msg.status == OutboxStatus.PENDING
    assert msg.idempotency_key == f"SESSION_BOOKED:{aid}"
    assert msg.payload["slotId"] == slot["id"] and msg.payload["course"] == "COMP 232"


def test_failed_booking_writes_no_outbox_row(client, tokens, uow_factory):
    slot = new_slot(client, tokens)
    booked(client, slot)
    with uow_factory() as uow:
        before = len(uow.outbox.due(utcnow() + timedelta(days=1), 10_000))
    loser = _login(client, "student_a")
    r = client.post(f"/slots/{slot['id']}/appointments", headers={**loser, **BOOK_KEY()})
    assert r.status_code == 409                                           # rolled back
    with uow_factory() as uow:
        assert len(uow.outbox.due(utcnow() + timedelta(days=1), 10_000)) == before


def test_cancel_writes_cancelled_event(client, tokens, uow_factory):
    slot = new_slot(client, tokens)
    aid, who = booked(client, slot)
    client.delete(f"/appointments/{aid}", headers=who)
    assert message_for(uow_factory, aid, "SESSION_CANCELLED") is not None


def test_relay_delivers_and_marks_sent(client, tokens, uow_factory):
    clock = Clock()
    drain(uow_factory, FakeNotifier(), clock)
    slot = new_slot(client, tokens)
    aid, who = booked(client, slot)
    notifier = FakeNotifier("ok")
    stats = OutboxRelay(uow_factory, notifier, clock=clock).run_once()
    assert stats.sent == 1 and notifier.calls == [f"SESSION_BOOKED:{aid}"]
    msg = message_for(uow_factory, aid)
    assert msg.status == OutboxStatus.SENT and msg.attempts == 1


def test_transient_failures_retry_with_backoff_then_succeed(client, tokens, uow_factory):
    clock = Clock()
    drain(uow_factory, FakeNotifier(), clock)
    slot = new_slot(client, tokens)
    aid, who = booked(client, slot)
    relay = OutboxRelay(uow_factory, FakeNotifier("transient", "transient", "ok"),
                        clock=clock, base_delay=2, rng=lambda: 1.0)   # rng=1 -> no jitter

    assert relay.run_once().retried == 1
    msg = message_for(uow_factory, aid)
    assert msg.status == OutboxStatus.PENDING and msg.attempts == 1
    assert msg.next_attempt_at == clock.now + timedelta(seconds=2)       # 2 * 2^0
    assert relay.run_once().retried == 0                                  # not due yet

    clock.now += timedelta(seconds=2)
    relay.run_once()
    assert message_for(uow_factory, aid).next_attempt_at == clock.now + timedelta(seconds=4)  # 2 * 2^1

    clock.now += timedelta(seconds=4)
    assert relay.run_once().sent == 1
    assert message_for(uow_factory, aid).status == OutboxStatus.SENT


def test_exhausted_retries_go_to_dead_letter_and_booking_survives(client, tokens, uow_factory):
    clock = Clock()
    drain(uow_factory, FakeNotifier(), clock)
    slot = new_slot(client, tokens)
    aid, who = booked(client, slot)
    relay = OutboxRelay(uow_factory, FakeNotifier(*["transient"] * 3), clock=clock,
                        max_attempts=3, base_delay=1)
    for _ in range(3):
        relay.run_once()
        clock.now += timedelta(minutes=5)
    msg = message_for(uow_factory, aid)
    assert msg.status == OutboxStatus.DEAD and msg.attempts == 3
    with uow_factory() as uow:
        dead = [d for d in uow.outbox.list_dead() if d.outbox_id == msg.id]
    assert dead and dead[0].audit_status == "FAILED_MANUAL_AUDIT"
    # the booking is NOT rolled back
    mine = client.get("/users/me/appointments", headers=who).json()
    assert any(a["appointmentId"] == aid and a["status"] == "confirmed" for a in mine)


def test_permanent_error_is_dead_lettered_immediately_and_can_be_requeued(client, tokens, uow_factory):
    clock = Clock()
    drain(uow_factory, FakeNotifier(), clock)
    slot = new_slot(client, tokens)
    aid, who = booked(client, slot)
    OutboxRelay(uow_factory, FakeNotifier("permanent"), clock=clock).run_once()
    msg = message_for(uow_factory, aid)
    assert msg.status == OutboxStatus.DEAD and msg.attempts == 1

    with uow_factory() as uow:                                 # the human step
        assert uow.outbox.requeue(msg.id, clock.now)
        uow.commit()
    assert OutboxRelay(uow_factory, FakeNotifier("ok"), clock=clock).run_once().sent == 1
    assert message_for(uow_factory, aid).status == OutboxStatus.SENT
    with uow_factory() as uow:
        assert [d.audit_status for d in uow.outbox.list_dead() if d.outbox_id == msg.id] == ["REQUEUED"]


def test_claim_is_exclusive(client, tokens, uow_factory):
    slot = new_slot(client, tokens)
    aid, who = booked(client, slot)
    msg = message_for(uow_factory, aid)
    now = utcnow() + timedelta(seconds=1)
    results = []
    for _ in range(2):    # two workers, same snapshot of the message
        with uow_factory() as uow:
            results.append(uow.outbox.claim(msg.id, msg.attempts, now, now + timedelta(seconds=30)))
            uow.commit()
    assert results == [True, False]


def test_relay_survives_unexpected_adapter_error(client, tokens, uow_factory):
    class Broken:
        def send(self, *a):
            raise RuntimeError("bug in adapter")
    clock = Clock()
    drain(uow_factory, FakeNotifier(), clock)
    slot = new_slot(client, tokens)
    aid, who = booked(client, slot)
    assert OutboxRelay(uow_factory, Broken(), clock=clock).run_once().retried == 1
    assert "bug in adapter" in message_for(uow_factory, aid).last_error


# ------------------------------------------------- HTTP adapter <-> mock provider
class _TestClientSession:
    """Lets HttpNotifier (requests-based) talk to the mock provider in-process."""

    def __init__(self, tc):
        self.tc = tc

    def post(self, url, json, headers, timeout):
        return self.tc.post("/notify", json=json, headers=headers)


@pytest.fixture
def provider():
    with TestClient(mock_app) as tc:
        tc.post("/reset")
        yield tc
        tc.post("/reset")


def test_http_notifier_against_mock_provider(provider):
    n = HttpNotifier("http://mock", session=_TestClientSession(provider))
    n.send("SESSION_BOOKED", {"x": 1}, "key-1", "corr-1")
    n.send("SESSION_BOOKED", {"x": 1}, "key-1", "corr-1")      # retry: de-duplicated
    delivered = provider.get("/notifications").json()
    assert len(delivered) == 1 and delivered[0]["correlationId"] == "corr-1"
    assert provider.get("/control").json()["duplicates"] == 1

    provider.post("/control", json={"mode": "fail"})
    with pytest.raises(NotificationError) as e:
        n.send("SESSION_BOOKED", {}, "key-2", None)
    assert not e.value.permanent

    provider.post("/control", json={"mode": "reject"})
    with pytest.raises(NotificationError) as e:
        n.send("SESSION_BOOKED", {}, "key-3", None)
    assert e.value.permanent

    provider.post("/control", json={"mode": "flaky", "failures": 1})
    with pytest.raises(NotificationError):
        n.send("SESSION_BOOKED", {}, "key-4", None)
    n.send("SESSION_BOOKED", {}, "key-4", None)                 # second call succeeds


def test_http_notifier_maps_timeouts_and_connection_errors():
    class Raising:
        def __init__(self, exc):
            self.exc = exc

        def post(self, *a, **k):
            raise self.exc
    for exc in (requests.Timeout(), requests.ConnectionError()):
        with pytest.raises(NotificationError) as e:
            HttpNotifier("http://x", session=Raising(exc)).send("E", {}, "k", None)
        assert not e.value.permanent
