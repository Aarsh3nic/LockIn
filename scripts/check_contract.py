"""Contract conformance check: does the RUNNING service match openapi.yaml?

    python scripts/check_contract.py                       # against http://localhost:8000
    python scripts/check_contract.py http://host:port

Runs a full workflow (login, list, publish, edit, book incl. blockCount, replay, conflict,
IDOR, cancel, complete, history, health, errors) on a freshly created slot, and checks every
response against the contract:
  * the path + method is documented,
  * the status code is documented for that operation,
  * the Content-Type is one the contract lists,
  * the JSON body validates against the documented JSON Schema (draft 2020-12).
Exit code 0 = conforms, 1 = at least one violation. The same ContractValidator also checks
every response produced by the pytest suite (tests/test_zz_contract.py).
"""
from __future__ import annotations

import json
import random
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

SPEC_PATH = Path(__file__).resolve().parent.parent / "openapi.yaml"
NON_API = ("/app", "/docs", "/redoc", "/openapi.json")   # test console + docs, not the API


class ContractValidator:
    def __init__(self, spec: dict):
        self.spec = spec
        self.components = spec.get("components", {})
        # Literal paths first, so /users/me/credits never matches a {param} template.
        self.routes = sorted(
            ((re.compile("^" + re.sub(r"\{[^/]+\}", "[^/]+", p) + "$"), p) for p in spec["paths"]),
            key=lambda r: r[1].count("{"))
        self.exercised: set[str] = set()

    @classmethod
    def from_file(cls, path: Path = SPEC_PATH) -> "ContractValidator":
        return cls(yaml.safe_load(path.read_text()))

    def operations(self) -> set[str]:
        return {f"{m.upper()} {p}" for p, item in self.spec["paths"].items() for m in item}

    def check(self, method: str, path: str, status: int, content_type: str | None,
              body: bytes) -> list[str]:
        if path == "/" or any(path == p or path.startswith(p + "/") for p in NON_API):
            return []
        where = f"{method} {path} -> {status}"
        template = next((t for rx, t in self.routes if rx.match(path)), None)
        op = self.spec["paths"].get(template, {}).get(method.lower()) if template else None
        if op is None:
            # Unknown routes must still answer with a documented error shape.
            if status in (404, 405) and (content_type or "").startswith("application/problem+json"):
                return self._validate_schema({"$ref": "#/components/schemas/ProblemDetails"}, body, where)
            return [f"{where}: path/method not in the contract"]
        self.exercised.add(f"{method.upper()} {template}")
        response = op["responses"].get(str(status)) or op["responses"].get("default")
        if response is None:
            return [f"{where}: status {status} not documented (documented: {sorted(op['responses'])})"]
        content = response.get("content")
        if not content:
            return [] if not body else [f"{where}: body returned but none documented"]
        media = (content_type or "").split(";")[0].strip()
        if media not in content:
            return [f"{where}: Content-Type {media!r} not in {sorted(content)}"]
        return self._validate_schema(content[media].get("schema", {}), body, where)

    def _validate_schema(self, schema: dict, body: bytes, where: str) -> list[str]:
        try:
            data = json.loads(body or b"null")
        except ValueError:
            return [f"{where}: body is not JSON"]
        root = {**schema, "components": self.components}   # lets '#/components/...' refs resolve
        return [f"{where}: {'/'.join(map(str, e.absolute_path)) or '<body>'}: {e.message}"
                for e in Draft202012Validator(root).iter_errors(data)]


# ------------------------------------------------------------------ live check
def main() -> int:
    import requests

    base = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/")
    pw = __import__("os").getenv("SEED_PASSWORD", "lockin-demo")
    v = ContractValidator.from_file()
    problems: list[str] = []
    http = requests.Session()

    def call(method, path, token=None, **kw):
        headers = kw.pop("headers", {})
        if token:
            headers["Authorization"] = f"Bearer {token}"
        r = http.request(method, base + path, headers=headers, timeout=15, **kw)
        found = v.check(method, path.split("?")[0], r.status_code, r.headers.get("content-type"), r.content)
        problems.extend(found)
        print(f"  {'OK ' if not found else 'BAD'} {method:<6} {path:<45} {r.status_code}")
        return r

    def login(user):
        return call("POST", "/auth/login", json={"username": user, "password": pw}).json()["accessToken"]

    key = lambda: {"Idempotency-Key": uuid.uuid4().hex}  # noqa: E731
    print(f"Checking {base} against {SPEC_PATH.name}\n")
    call("GET", "/health/live")
    call("GET", "/health/ready")
    call("POST", "/auth/login", json={"username": "student_a", "password": "wrong"})
    call("POST", "/auth/login", json={"username": "x", "password": "y", "extra": 1})
    tutor, stu, other, tutor2 = login("tutor_1"), login("student_h"), login("student_i"), login("tutor_2")

    # A random free hour, so reruns don't clash with the tutor's earlier slots (409 schedule_conflict).
    start = (datetime.now(timezone.utc) + timedelta(days=30, hours=2 * random.randrange(5000))
             ).replace(minute=0, second=0, microsecond=0)
    slots = []
    for i in range(3):
        t = (start + timedelta(minutes=15 * i)).isoformat().replace("+00:00", "Z")
        slots.append(call("POST", "/slots", tutor, json={"courseCode": "SOEN 387",
                                                          "location": "Contract room", "startTime": t}).json())
    s0, s1, s2 = (s["id"] for s in slots)
    call("GET", "/slots?courseCode=SOEN%20387")
    call("GET", f"/slots/{s0}")
    call("GET", "/slots/s_missing")
    call("PATCH", f"/slots/{s2}", tutor, json={"location": "Contract room"})
    call("PATCH", f"/slots/{s2}", tutor2, json={"location": "x"})
    call("GET", "/users/me/credits")
    call("POST", f"/slots/{s0}/appointments", stu)                                   # missing key
    k = key()
    booked = call("POST", f"/slots/{s0}/appointments", stu, headers=k, json={"blockCount": 2})
    if booked.status_code != 201:
        print(f"\nCannot continue the workflow: booking returned {booked.status_code} "
              f"({booked.json().get('code')}). If it is rate_limited, wait ~30 s and run again.")
        return 2
    receipt = booked.json()
    call("POST", f"/slots/{s0}/appointments", stu, headers=k, json={"blockCount": 2})  # replay
    call("POST", f"/slots/{s0}/appointments", other, headers=key())                  # conflict
    call("POST", f"/slots/{s2}/appointments", other, headers=key(), json={"blockCount": 9})
    call("GET", "/users/me/appointments", stu)
    call("GET", "/users/me/credits", stu)
    call("GET", "/users/me/credits/history?limit=5", stu)
    call("DELETE", f"/appointments/{receipt['appointmentIds'][1]}", other)          # IDOR
    call("DELETE", f"/appointments/{receipt['appointmentIds'][1]}", stu)            # cancel
    call("POST", f"/appointments/{receipt['appointmentId']}/complete", tutor, headers=key())
    call("DELETE", f"/slots/{s1}", tutor)                                            # reopened -> removable
    call("DELETE", f"/slots/{s2}", tutor)
    call("GET", "/does-not-exist")

    missing = sorted(v.operations() - v.exercised)
    print(f"\nOperations exercised: {len(v.exercised)}/{len(v.operations())}"
          + (f" (not exercised: {', '.join(missing)})" if missing else ""))
    for p in problems:
        print("VIOLATION:", p)
    print("RESULT:", "service conforms to openapi.yaml" if not problems else f"{len(problems)} violation(s)")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
