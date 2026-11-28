"""Test fixtures: every test session gets its own throw-away database, built with the real
Alembic migrations and the real seed data.

Default: a temp SQLite file.  To run the suite on PostgreSQL instead, set TEST_DATABASE_URL
to an EMPTY database (the tests create data in it):
    TEST_DATABASE_URL=postgresql+psycopg2://lockin:lockin@localhost:5432/lockin_test pytest
"""
import os
import tempfile
from pathlib import Path

import pytest

_tmp = Path(tempfile.mkdtemp(prefix="lockin-test-"))
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{_tmp / 'test.db'}"
os.environ["JWT_SECRET"] = "test-secret-test-secret-test-secret-0123456789"
os.environ["SEED_PASSWORD"] = "pw-for-tests"
os.environ["BOOKING_RATE_BURST"] = "100000"   # functional tests book a lot; the limiter has its own tests

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
command.upgrade(Config(str(ROOT / "alembic.ini")), "head")

from app.data import seed  # noqa: E402

seed.main()

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

PASSWORD = "pw-for-tests"


# Every (method, path, status, content-type, body) the suite sees; validated against
# openapi.yaml at the end by tests/test_zz_contract.py.
RECORDED: list[tuple] = []


def _record(response):
    response.read()
    RECORDED.append((response.request.method, response.request.url.path, response.status_code,
                     response.headers.get("content-type"), response.content))


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        c.event_hooks = {"request": [], "response": [_record]}
        yield c


@pytest.fixture(scope="session")
def service():
    return app.state.service


def _login(client, username):
    r = client.post("/auth/login", json={"username": username, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['accessToken']}"}


@pytest.fixture(scope="session")
def tokens(client):
    names = ["student_a", "student_b", "student_c", "tutor_1", "tutor_2"]
    return {n: _login(client, n) for n in names}
