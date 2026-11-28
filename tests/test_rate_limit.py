"""Stability measure: per-user token bucket on booking."""
from app.interface.rate_limit import TokenBucketLimiter
from tests.test_api import BOOK_KEY


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_bucket_allows_burst_then_refills():
    clock = Clock()
    lim = TokenBucketLimiter(per_minute=60, burst=3, clock=clock)   # 1 token / second
    assert [lim.acquire("u") for _ in range(3)] == [0, 0, 0]
    wait = lim.acquire("u")
    assert 0.9 < wait <= 1.0
    clock.t += 1.0
    assert lim.acquire("u") == 0
    assert lim.acquire("other-user") == 0                           # buckets are per user


def test_booking_endpoint_returns_429_with_retry_after(client, tokens):
    original = client.app.state.booking_limiter
    client.app.state.booking_limiter = TokenBucketLimiter(per_minute=6, burst=2)
    try:
        codes = []
        for _ in range(3):
            r = client.post("/slots/s_does_not_matter/appointments",
                            headers={**tokens["student_c"], **BOOK_KEY()})
            codes.append(r.status_code)
        assert codes[:2] == [404, 404]          # passes the limiter, then normal handling
        assert codes[2] == 429
        assert r.json()["code"] == "rate_limited" and int(r.headers["Retry-After"]) >= 1
        other = client.post("/slots/s_does_not_matter/appointments",
                            headers={**tokens["student_b"], **BOOK_KEY()})
        assert other.status_code == 404         # another user is unaffected
    finally:
        client.app.state.booking_limiter = original


def test_unauthenticated_request_is_401_not_429(client):
    assert client.post("/slots/x/appointments", headers=BOOK_KEY()).status_code == 401
