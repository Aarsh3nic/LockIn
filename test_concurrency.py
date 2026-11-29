"""Race-condition demo: N students book the SAME slot at the SAME instant.

    python test_concurrency.py                      # against http://localhost:8000
    python test_concurrency.py http://host:port     # or another URL
    N_REQUESTS=20 python test_concurrency.py

Expected: exactly 1 x 201 Created and (N-1) x 409 slot_already_booked,
slot ends as status=booked / version=2, and exactly ONE credit was charged in total.
Exit code 0 = protected, 1 = race NOT prevented, 2 = inconclusive (rate-limited, retry later).
"""
import os
import random
import sys
import threading
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone

import requests

BASE = (sys.argv[1] if len(sys.argv) > 1 else os.getenv("BASE_URL", "http://localhost:8000")).rstrip("/")
PASSWORD = os.getenv("SEED_PASSWORD", "lockin-demo")
N = int(os.getenv("N_REQUESTS", "10"))
STUDENTS = [f"student_{c}" for c in "abcdefghij"]


def login(username: str) -> dict:
    r = requests.post(f"{BASE}/auth/login", json={"username": username, "password": PASSWORD}, timeout=15)
    r.raise_for_status()
    return r.json()


def auth(tok: dict) -> dict:
    return {"Authorization": f"Bearer {tok['accessToken']}"}


def credits(tok: dict) -> int:
    return requests.get(f"{BASE}/users/me/credits", headers=auth(tok), timeout=15).json()["credits"]


def main() -> int:
    tutor = login("tutor_1")
    # A random hour, so reruns don't clash with the tutor's earlier slots (409 schedule_conflict).
    start = (datetime.now(timezone.utc) + timedelta(days=3, hours=2 * random.randrange(5000))).replace(microsecond=0)
    r = requests.post(f"{BASE}/slots", headers=auth(tutor), timeout=15, json={
        "courseCode": "MATH 204", "location": "Concurrency test room",
        "startTime": start.isoformat().replace("+00:00", "Z")})
    r.raise_for_status()
    slot = r.json()
    print(f"Created fresh slot {slot['id']} (status={slot['status']}, version={slot['version']})")

    names = [STUDENTS[i % len(STUDENTS)] for i in range(N)]
    tokens = {n: login(n) for n in set(names)}
    before = {n: credits(t) for n, t in tokens.items()}

    barrier = threading.Barrier(N)
    results: list[tuple[str, int, str]] = [("", 0, "")] * N

    def worker(i: int) -> None:
        name = names[i]
        headers = {**auth(tokens[name]), "Idempotency-Key": str(uuid.uuid4())}
        barrier.wait()  # everybody fires at the same instant
        resp = requests.post(f"{BASE}/slots/{slot['id']}/appointments", headers=headers,
                             json={}, timeout=30)
        code = resp.json().get("code", "") if resp.status_code != 201 else "confirmed"
        results[i] = (name, resp.status_code, code)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(N)]
    print(f"Firing {N} simultaneous booking requests at {slot['id']} ...\n")
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    for i, (name, status, code) in enumerate(results, 1):
        print(f"  request {i:>2}  {name:<10} -> {status} {code}")

    tally = Counter(status for _, status, _ in results)
    final = requests.get(f"{BASE}/slots/{slot['id']}", timeout=15).json()
    charged = sum(before[n] - credits(t) for n, t in tokens.items())

    print(f"\nSummary: {tally.get(201, 0)} x 201 Created, {tally.get(409, 0)} x 409 Conflict, "
          f"other: {N - tally.get(201, 0) - tally.get(409, 0)}")
    print(f"Slot in DB: status={final['status']}, version={final['version']}")
    print(f"Credits charged across all students: {charged}")

    ok = (tally.get(201, 0) == 1 and tally.get(409, 0) == N - 1
          and final["status"] == "booked" and final["version"] == 2 and charged == 1)
    limited = tally.get(429, 0)
    if not ok and limited and tally.get(201, 0) <= 1 and charged <= 1:
        # Not a concurrency failure: some students hit the per-user booking rate limit
        # (e.g. other scripts just booked as them). Still no double booking.
        print(f"\nRESULT: INCONCLUSIVE - {limited} request(s) were rate-limited (429), but there was "
              "no double booking. Wait ~30 s (or reseed) and run again.")
        return 2
    print("\nRESULT:", "PASS - no double booking" if ok else "FAIL - race not prevented")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
