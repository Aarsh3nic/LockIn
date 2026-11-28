"""Health checks, correlation ids and structured logs."""
import json
import logging

from app.context import correlation_id
from app.domain.exceptions import ServiceUnavailable
from app.domain.services import LockInService
from app.logging_config import JsonFormatter
from tests.test_api import book, new_slot
from tests.test_outbox import message_for


def test_liveness_and_readiness(client):
    assert client.get("/health/live").json() == {"status": "ok"}
    assert client.get("/health/ready").json() == {"status": "ready"}


def test_readiness_fails_when_database_is_down(client):
    class DeadUow:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return None

        def ping(self):
            raise ConnectionError("db down")

    original = client.app.state.service
    client.app.state.service = LockInService(DeadUow)
    try:
        r = client.get("/health/ready")
    finally:
        client.app.state.service = original
    assert r.status_code == 503 and r.json()["code"] == "not_ready"
    assert "db down" not in r.text      # no internal detail leaked


def test_service_check_ready_raises_domain_error():
    class Boom:
        def __enter__(self):
            raise OSError("refused")

        def __exit__(self, *a):
            return None
    try:
        LockInService(Boom).check_ready()
    except ServiceUnavailable:
        pass
    else:
        raise AssertionError("expected ServiceUnavailable")


def test_correlation_id_is_generated_and_returned(client):
    r = client.get("/slots")
    assert len(r.headers["X-Correlation-ID"]) == 32


def test_correlation_id_from_caller_is_echoed_and_in_errors(client):
    r = client.get("/slots/nope", headers={"X-Correlation-ID": "demo-123"})
    assert r.headers["X-Correlation-ID"] == "demo-123"
    assert r.json()["correlationId"] == "demo-123"


def test_unsafe_correlation_id_is_replaced(client):
    r = client.get("/slots", headers={"X-Correlation-ID": "bad id\nwith newline"})
    assert r.headers["X-Correlation-ID"] != "bad id\nwith newline"


def test_correlation_id_reaches_the_outbox(client, tokens, service):
    slot = new_slot(client, tokens)
    r = book(client, tokens, "student_a", slot, headers={"Idempotency-Key": "corr-" + slot["id"],
                                                         "X-Correlation-ID": "trace-" + slot["id"]})
    assert r.status_code == 201, r.text
    msg = message_for(service._uow_factory, r.json()["appointmentId"])
    assert msg.correlation_id == "trace-" + slot["id"]


def test_json_log_line_contains_correlation_id():
    token = correlation_id.set("abc")
    try:
        rec = logging.LogRecord("lockin.http", logging.INFO, __file__, 1, "request completed", (), None)
        rec.status = 201
        line = json.loads(JsonFormatter().format(rec))
    finally:
        correlation_id.reset(token)
    assert line["correlation_id"] == "abc" and line["status"] == 201 and line["level"] == "INFO"
