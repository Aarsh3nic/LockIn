"""Mock notification provider - stands in for a foreign email/SMS service we do NOT own.

Runs as a separate process / container and shares no code with LockIn.

    uvicorn mock_notifier.app:app --port 9000

    POST /notify          deliver a notification (requires Idempotency-Key; duplicates are
                          acknowledged but not delivered twice)
    GET  /notifications   what has been delivered so far
    GET  /control         current failure mode
    POST /control         change failure mode, e.g. {"mode": "fail"}
    POST /reset           forget deliveries and return to mode "ok"

Failure modes (to demonstrate failure handling live):
    ok      200, delivered
    fail    503 every time               -> LockIn retries with backoff, then dead-letters
    flaky   503 for the next N calls, then ok   ({"mode": "flaky", "failures": 2})
    slow    sleeps delaySeconds (default 5) before answering -> client timeout -> retry;
            the late delivery still lands, so the retry shows up as a duplicate
    reject  400 every time               -> permanent error, dead-lettered immediately
Initial mode can be set with MOCK_MODE.
"""
import os
import threading
import time
from datetime import datetime, timezone

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

app = FastAPI(title="Mock Notification Provider", version="1.0.0")

_lock = threading.Lock()
_state = {"mode": os.getenv("MOCK_MODE", "ok"), "failures": 0, "delay": 5.0}
_delivered: dict[str, dict] = {}   # idempotency key -> delivery
_calls = {"total": 0, "duplicates": 0}


class Control(BaseModel):
    mode: str
    failures: int = 2
    delaySeconds: float = 5.0


class Notification(BaseModel):
    type: str
    data: dict


@app.get("/control")
def get_control():
    with _lock:
        return {**_state, **_calls, "delivered": len(_delivered)}


@app.post("/control")
def set_control(body: Control):
    if body.mode not in ("ok", "fail", "flaky", "slow", "reject"):
        raise HTTPException(422, "mode must be ok, fail, flaky, slow or reject")
    with _lock:
        _state.update(mode=body.mode, failures=body.failures, delay=body.delaySeconds)
        return dict(_state)


@app.post("/reset")
def reset():
    with _lock:
        _state.update(mode="ok", failures=0, delay=5.0)
        _delivered.clear()
        _calls.update(total=0, duplicates=0)
    return {"status": "reset"}


@app.get("/notifications")
def notifications():
    with _lock:
        return list(_delivered.values())


@app.post("/notify")
def notify(body: Notification,
           idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
           correlation_id: str | None = Header(default=None, alias="X-Correlation-ID")):
    if not idempotency_key:
        raise HTTPException(400, "Idempotency-Key header is required")
    with _lock:
        _calls["total"] += 1
        mode, delay = _state["mode"], _state["delay"]
        if mode == "flaky":
            if _state["failures"] > 0:
                _state["failures"] -= 1
                raise HTTPException(503, "provider temporarily unavailable (flaky)")
            mode = "ok"
    if mode == "fail":
        raise HTTPException(503, "provider unavailable")
    if mode == "reject":
        raise HTTPException(400, "provider rejected the message")
    if mode == "slow":
        time.sleep(delay)
    with _lock:
        if idempotency_key in _delivered:          # retry of something already delivered
            _calls["duplicates"] += 1
            return {"status": "duplicate", "idempotencyKey": idempotency_key}
        _delivered[idempotency_key] = {
            "idempotencyKey": idempotency_key, "type": body.type, "data": body.data,
            "correlationId": correlation_id,
            "deliveredAt": datetime.now(timezone.utc).isoformat()}
    return {"status": "delivered", "idempotencyKey": idempotency_key}
