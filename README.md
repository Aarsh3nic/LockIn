# LockIn: Peer Academic Tutoring Session Booking API

| | |
|---|---|
| **Company** | LockIn |
| **Founder** | A-Team (solo founder) |
| **Course** | SOEN 387, Web-Based Enterprise Application Design, Section F2262, Fall 2026 |
| **Status** | Week 9 milestone: running service over its published contract; domain and data layers; contended resource protected under concurrency; JWT authentication |

LockIn is a back-end service that lets students book 15-minute peer-tutoring sessions with upper-year tutors, paying with campus credits. Tutors publish time slots; students book them; when the tutor marks a session complete, the credit moves to the tutor. The service is consumed over HTTP through a published OpenAPI contract. A small HTML console is included **for testing only**.

**Tech stack:** Python 3.12+, FastAPI, Pydantic 2, SQLAlchemy 2, Alembic, PostgreSQL 16+ (SQLite for zero-setup runs), PyJWT, pytest, Docker / Docker Compose.

---

## Contents
1. [Feature list](#1-feature-list)
2. [Quick start](#2-quick-start) (SQLite · local PostgreSQL · Docker)
3. [Configuration](#3-configuration)
4. [How to test](#4-how-to-test) (automated · race demo · curl · Swagger · UI)
5. [API summary and error model](#5-api-summary-and-error-model)
6. [Architecture](#6-architecture)
7. [Data model, migrations and concurrency](#7-data-model-migrations-and-concurrency)
8. [Security](#8-security)
9. [How to change things](#9-how-to-change-things)
10. [Project layout](#10-project-layout)
11. [Known limitations and roadmap](#11-known-limitations-and-roadmap)

---

## 1. Feature list

| Area | What is implemented |
|---|---|
| Contract | OpenAPI 3.1 file `openapi.yaml` (generated from the code; Swagger UI at `/docs`). Errors are RFC 9457 `application/problem+json` with a stable `code`. |
| Layering | `app/interface` (HTTP) → `app/domain` (business rules) ← `app/data` (SQL). The domain depends only on abstract ports; an architecture test enforces this. |
| Contended resource | A tutor slot can be booked by exactly one student. Optimistic locking: `UPDATE tutor_slots ... WHERE id=? AND version=? AND status='open'`. |
| Idempotency | `Idempotency-Key` header required on booking and completion; a retry returns the original response (`Idempotent-Replayed: true`) and never charges twice. |
| Authentication | `POST /auth/login` returns a signed JWT (HS256, 60 min); bearer token on protected routes. |
| Authorization | Ownership and role checks in the service layer (students cancel only their own appointments; tutors edit, remove and complete only their own slots). |
| Business rules | 1 credit per booking; refund and slot re-opened on cancellation; no cancellation within 24 h of the start; credits never negative; booked slots cannot be edited or removed; +1 credit and +0.25 h to the tutor on completion. |
| Persistence | PostgreSQL or SQLite; two ordered Alembic migrations (`001` schema, `002` `version` column); data survives restarts. |
| Deployment | Configuration from environment variables only; Dockerfile (non-root, no debug) and Compose file with PostgreSQL. |
| Testing | 25 pytest tests, an HTTP race script, and a curl walkthrough script. |

---

## 2. Quick start

Prerequisites: Python 3.12 or newer. Optional: PostgreSQL, Docker.

### Option 1: SQLite (no database installation)
```bash
python3 -m venv .venv
source .venv/bin/activate                  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                       # Windows: copy .env.example .env
# edit .env: set JWT_SECRET to a random string of 32+ characters, e.g. the output of
#   python -c "import secrets;print(secrets.token_urlsafe(32))"
alembic upgrade head                       # create the schema (migrations 001, 002)
python -m app.data.seed                    # demo users, slots and appointments
uvicorn app.main:app --port 8000
```

### Option 2: Local PostgreSQL
```sql
-- psql -h localhost -U postgres
CREATE USER lockin WITH PASSWORD 'lockin';
CREATE DATABASE lockin OWNER lockin;
CREATE DATABASE lockin_test OWNER lockin;   -- optional, to run the test suite on PostgreSQL
```
In `.env`, comment out the SQLite `DATABASE_URL` line and use:
```
DATABASE_URL=postgresql+psycopg2://lockin:lockin@localhost:5432/lockin
```
Then run the same `alembic upgrade head`, `python -m app.data.seed` and `uvicorn app.main:app --port 8000`. To confirm which database is in use: `python -c "from app.config import get_database_url; print(get_database_url())"`.

### Option 3: Docker Compose (API + PostgreSQL in containers)
```bash
cp .env.example .env            # JWT_SECRET must be set
docker compose up --build       # waits for Postgres, migrates, seeds, serves on :8000
docker compose down             # stop (data kept in the lockin_pgdata volume)
docker compose down -v          # stop and delete the data
```
Inside Compose the API connects to the `db` container; the `DATABASE_URL` in `.env` is not used.

### Open
| URL | What |
|---|---|
| http://localhost:8000/ | Test console (redirects to `/app/`) |
| http://localhost:8000/docs | Swagger UI (interactive contract) |
| http://localhost:8000/openapi.json | Machine-readable contract (same as `openapi.yaml`) |

### Demo accounts
Password for all accounts: `lockin-demo` (the `SEED_PASSWORD` value at seed time).

| Username | Role | Notes |
|---|---|---|
| `student_a` | student | 8 credits; owns appointments `a_demo_1` (in 7 days) and `a_demo_soon` (in 3 hours) |
| `student_b` … `student_j` | student | 10 credits each |
| `tutor_1` (Tara Tutor) | tutor | owns `s_demo_math1`, `s_demo_math2`, `s_demo_comp1`, `s_demo_booked` |
| `tutor_2` (Theo Tutor) | tutor | owns `s_demo_phys1`, `s_demo_chem1`, `s_demo_soon` |

Seed slot times are relative to when the seed runs. Reseed (see [Reset](#reset)) shortly before testing so that `a_demo_soon` is still within 24 hours.

---

## 3. Configuration

All configuration comes from environment variables; there are no secrets in the code. A local `.env` file is loaded for convenience (real environment variables take precedence) and is git-ignored.

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./lockin.db` | SQLAlchemy URL (SQLite or `postgresql+psycopg2://…`). Used by the app **and** by Alembic. |
| `JWT_SECRET` | *(required, at least 16 chars; 32+ recommended)* | Token signing key. The app refuses to start without it. |
| `JWT_EXPIRE_MINUTES` | `60` | Token lifetime. |
| `SEED_PASSWORD` | `lockin-demo` | Password given to seeded demo accounts. |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | `lockin` | Docker Compose only. |
| `TEST_DATABASE_URL` | *(unset)* | Tests only: run the suite on this (empty) database instead of a temporary SQLite file. |

---

## 4. How to test

### 4.1 Automated tests
```bash
pytest -q                                   # 25 tests on a temporary SQLite DB built with the real migrations + seed
TEST_DATABASE_URL=postgresql+psycopg2://lockin:lockin@localhost:5432/lockin_test pytest -q   # same suite on PostgreSQL (empty DB)
python scripts/export_openapi.py --check    # verifies openapi.yaml matches the running code
```
| Test file | Covers |
|---|---|
| `tests/test_api.py` (21) | login, missing/forged/`alg:none` tokens, validation (422, no stack trace), booking, credits, idempotent replay, key reuse, missing key, double booking, `studentId` claim, roles, IDOR, 24 h rule, refund + re-open, tutor ownership, booked-slot guards, completion transfer (once), 404 format |
| `tests/test_concurrency.py` (2) | 10 threads booking one slot: exactly one wins, `version == 2`; 6 same-key retries: one booking, identical receipts |
| `tests/test_layering.py` (2) | domain imports no web/DB frameworks; routes do not import the data layer |

### 4.2 Concurrency demonstration (server must be running)
```bash
python test_concurrency.py                          # 10 simultaneous bookings of one fresh slot
python test_concurrency.py http://localhost:8000    # explicit URL
N_REQUESTS=30 python test_concurrency.py            # more contention
```
Expected output ends with:
```
Summary: 1 x 201 Created, 9 x 409 Conflict, other: 0
Slot in DB: status=booked, version=2
Credits charged across all students: 1

RESULT: PASS - no double booking
```
Each run charges one credit to one student; reseed between repeated runs if you want identical numbers.

### 4.3 Scripted curl walkthrough
On a freshly seeded database:
```bash
bash scripts/demo_curl.sh                       # or: bash scripts/demo_curl.sh http://host:port
```
It runs 16 scenarios, each heading stating the expected result (201, replay, 422, 400, 409, 403, 401, …).

### 4.4 Manual scenarios with curl
```bash
B=http://localhost:8000
login(){ curl -s -X POST $B/auth/login -H 'Content-Type: application/json' \
  -d "{\"username\":\"$1\",\"password\":\"lockin-demo\"}" | python3 -c 'import sys,json;print(json.load(sys.stdin)["accessToken"])'; }
A=$(login student_a); SB=$(login student_b); T2=$(login tutor_2)
```
| # | Scenario | Command | Expected |
|---|---|---|---|
| 1 | Idempotent booking | `curl -i -X POST $B/slots/s_demo_math1/appointments -H "Authorization: Bearer $SB" -H "Idempotency-Key: k1"` (run twice) | 201, then 201 with the same body and `Idempotent-Replayed: true`; one credit charged |
| 2 | Key reused for another slot | same with `s_demo_math2` and key `k1` | 422 `idempotency_key_reused` |
| 3 | Missing key | omit `-H "Idempotency-Key: …"` | 400 `idempotency_key_required` |
| 4 | Double booking | `student_a` books `s_demo_math1` with a new key | 409 `slot_already_booked` |
| 5 | **IDOR defence** | `curl -X DELETE $B/appointments/a_demo_1 -H "Authorization: Bearer $SB"` | 403 `forbidden`; appointment unchanged |
| 6 | 24-hour rule | `curl -X DELETE $B/appointments/a_demo_soon -H "Authorization: Bearer $A"` | 409 `too_late_to_cancel` |
| 7 | Missing / forged token | `curl $B/users/me/credits` (no header, or `Bearer x.y.z`) | 401 `unauthorized` |
| 8 | Tutor ownership | `curl -X PATCH $B/slots/s_demo_math2 -H "Authorization: Bearer $T2" -H 'Content-Type: application/json' -d '{"location":"x"}'` | 403 |
| 9 | Unknown field | `POST /auth/login` with an extra `"admin":true` | 422 `validation_error` |

### 4.5 Swagger UI
Open `/docs`, call `POST /auth/login`, copy `accessToken`, click **Authorize**, paste it, then use *Try it out* on any endpoint. Enter an `Idempotency-Key` (e.g. `k1`) for booking and completion.

### 4.6 Test console
Open `/`. As a student: browse and filter slots, book, see balance and appointments, cancel. As a tutor: publish slots, see bookings on your slots, mark sessions complete. API errors are shown with their `detail` message.

### 4.7 Inspecting the database (PostgreSQL)
```sql
SELECT * FROM alembic_version;                                   -- 002
SELECT username, role, credits, hours_earned FROM users ORDER BY username;
SELECT id, status, version, start_time FROM tutor_slots ORDER BY start_time;
SELECT id, slot_id, student_id, status FROM appointments;
```
With Docker: `docker compose exec db psql -U lockin -d lockin`.

### Reset
| Database | Reset |
|---|---|
| SQLite | `rm -f lockin.db lockin.db-wal lockin.db-shm && alembic upgrade head && python -m app.data.seed` |
| PostgreSQL | `alembic downgrade base && alembic upgrade head && python -m app.data.seed` |
| Docker | `docker compose down -v && docker compose up --build` |

---

## 5. API summary and error model

| Method & path | Auth | Description |
|---|---|---|
| `POST /auth/login` | none | Returns `{accessToken, tokenType, expiresIn, userId, displayName, role}` |
| `GET /slots` | none | Lists slots. Filters: `courseCode`, `location`, `startsAfter`, `startsBefore`, `tutorId`, `status` (`open` default, `booked`, `all`) |
| `GET /slots/{id}` | none | One slot (includes `version`) |
| `POST /slots` | tutor | Publish a 15-minute slot `{courseCode, location, startTime}` → 201 |
| `PATCH /slots/{id}` | owning tutor | Edit `location` / `startTime` of an open slot (409 if booked) |
| `DELETE /slots/{id}` | owning tutor | Remove an open slot (soft delete) → 204 |
| `POST /slots/{id}/appointments` | student | Book. **Requires `Idempotency-Key`.** Optional body `{studentId}` must equal the caller → 201 receipt |
| `POST /appointments/{id}/complete` | the slot's tutor | Mark attended: +1 credit, +0.25 h to the tutor. **Requires `Idempotency-Key`** |
| `DELETE /appointments/{id}` | owning student | Cancel (≥ 24 h before start): refund, slot re-opened |
| `GET /users/me/credits` | any | Caller's balance and hours |
| `GET /users/me/appointments` | any | Student: own bookings. Tutor: bookings on own slots |

**Error format** (RFC 9457, `Content-Type: application/problem+json`):
```json
{"type": "https://lockin.example/problems/slot-already-booked", "title": "Slot already booked",
 "status": 409, "code": "slot_already_booked", "detail": "Slot already booked",
 "instance": "/slots/s_demo_math1/appointments"}
```
| Status | `code` values |
|---|---|
| 400 | `idempotency_key_required` |
| 401 | `unauthorized` (missing/invalid/expired token), `invalid_credentials` |
| 403 | `forbidden` |
| 404 | `slot_not_found`, `appointment_not_found`, `not_found` |
| 409 | `slot_already_booked`, `slot_in_past`, `too_late_to_cancel`, `insufficient_credits`, `invalid_appointment_state` |
| 422 | `validation_error` (with an `errors` list), `idempotency_key_reused` |
| 500 | `internal_error` (generic message; never a stack trace) |

---

## 6. Architecture

```
            ┌───────────────────────── app/interface ─────────────────────────┐
 HTTP ───►  │ routes.py (thin handlers)  auth.py (JWT)  schemas.py  errors.py │
            └──────────────────────────────┬──────────────────────────────────┘
                                           │ calls
            ┌──────────────────────────────▼─────────── app/domain ───────────┐
            │ services.py  LockInService (all business rules, one UoW each)   │
            │ models.py (entities + rules)  exceptions.py  security.py        │
            │ ports.py  (Protocol interfaces: repositories, UnitOfWork)       │
            └──────────────────────────────▲──────────────────────────────────┘
                                           │ implements
            ┌──────────────────────────────┴───────────── app/data ───────────┐
            │ repositories.py (all SQL, optimistic lock, SqlAlchemyUnitOfWork)│
            │ orm.py  database.py  seed.py                                    │
            └──────────────────────────────┬──────────────────────────────────┘
                                           ▼
                             PostgreSQL / SQLite  (Alembic 001, 002)
```
- **Dependency rule:** Interface → Domain ← Data. `app/main.py` (composition root) is the only module that knows all three and injects the SQL unit of work into `LockInService`.
- **Handlers only translate:** each route parses the request, calls one service method and converts the result. Swapping REST for another interface style would only replace `app/interface/`.
- **Patterns:** Service Layer, Domain Model, Repository, Data Mapper, Unit of Work, Optimistic Offline Lock.
- **Enforced** by `tests/test_layering.py`.

---

## 7. Data model, migrations and concurrency

**Tables** (`alembic/versions/001_initial_tables.py`):

| Table | Key columns | Constraints |
|---|---|---|
| `users` | `id`, `username` (unique), `role`, `password_hash`, `credits`, `hours_earned` | `CHECK role IN ('student','tutor')`, `CHECK credits >= 0` |
| `tutor_slots` | `id`, `tutor_id` → users, `course_code`, `location`, `start_time`, `duration_minutes`, `status`, `version` (002) | `CHECK status IN ('open','booked','removed')`; index `(course_code, start_time)` |
| `appointments` | `id`, `slot_id` → tutor_slots, `student_id` → users, `status`, `created_at` | `CHECK status IN (...)`; **partial unique index: one non-cancelled appointment per slot** |
| `idempotency_records` | PK `(user_id, idempotency_key)`, `operation`, `status_code`, `response_json`, `created_at` | |

**Migrations:** `001` creates the schema; `002` adds `tutor_slots.version INTEGER NOT NULL DEFAULT 1`. Both have `downgrade()`. Useful commands: `alembic current`, `alembic history`, `alembic downgrade -1`.

**The race and its prevention.** Two students read the same slot as `open, version 1` and both try to book it. Booking runs in one transaction:
```sql
UPDATE tutor_slots SET status='booked', version=version+1
 WHERE id=:id AND version=:expected AND status='open';      -- rows affected: 1 = won, 0 = lost
UPDATE users SET credits=credits-1 WHERE id=:student AND credits>=1;
INSERT INTO appointments ...;  INSERT INTO idempotency_records ...;  COMMIT;
```
The database applies the first UPDATE atomically; the second matches zero rows, the transaction rolls back, and the caller receives `409 slot_already_booked`. Edits and removals use the same versioned guard, so a tutor's stale edit cannot overwrite a booking (no lost update). **Optimistic** locking was chosen because contention on a slot is short and bursty, reads (browsing) never block, and no locks are held while a request is processed; the losing request gets an immediate, clean conflict. The partial unique index and `CHECK credits >= 0` are database-level safety nets.

---

## 8. Security

- **Authentication:** JWT HS256 signed with `JWT_SECRET`; algorithm pinned on decode (blocks `alg: none`); `exp` and `sub` required; missing, forged or expired tokens return 401.
- **Authorization in the service layer:** the caller's identity comes only from the token. Ownership checks (`Appointment.assert_owned_by`, `TutorSlot.assert_owned_by`) and role checks (reloaded from the database, not trusted from the token) run inside `LockInService`.
- **Attack defended (demonstrated):** IDOR / broken object-level authorization on `DELETE /appointments/{id}`: another student's appointment id returns 403 and nothing changes. A `studentId` in the booking body that differs from the token is also rejected (403).
- **Replay safety:** `Idempotency-Key` makes retried bookings and completions return the original result without repeating the side effect.
- **Passwords:** salted PBKDF2-HMAC-SHA256 (120 000 iterations), constant-time comparison; the same error for unknown user and wrong password.
- **Input validation:** typed Pydantic models with length limits; unknown JSON fields rejected; course-code pattern; parameterised SQL via SQLAlchemy.
- **No stack traces:** unhandled errors are logged server-side and returned as a generic `internal_error`; validation errors never echo the submitted values.
- **Secrets:** environment only; `.env` is git- and docker-ignored; the app and Compose refuse to start without `JWT_SECRET`.
- The demo accounts and seed password are for local testing only.

---

## 9. How to change things

| Change | Where |
|---|---|
| Business numbers (cancellation window, booking cost, slot length) | Constants at the top of `app/domain/models.py` (`CANCELLATION_WINDOW`, `BOOKING_COST_CREDITS`, `SLOT_MINUTES`) |
| A business rule | `app/domain/services.py` (use case) or the entity method in `app/domain/models.py`. Never in `routes.py`. |
| A new error | Subclass `DomainError` in `app/domain/exceptions.py`, add its status to `STATUS_BY_ERROR` in `app/interface/errors.py` |
| A response field | `app/interface/schemas.py` (model + converter function), then `python scripts/export_openapi.py` |
| A new endpoint | Handler in `app/interface/routes.py` calling a new service method; regenerate `openapi.yaml` |
| SQL / queries | `app/data/repositories.py` (and the port in `app/domain/ports.py` if the signature changes) |
| The schema | New migration `alembic/versions/003_<name>.py` with `down_revision = "002"`, mirror it in `app/data/orm.py`, run `alembic upgrade head`. Never edit 001/002. |
| Demo data | `app/data/seed.py` (only applies to an empty database) |

After any change: `pytest -q`, `python scripts/export_openapi.py --check`, and `python test_concurrency.py` against a running server.

---

## 10. Project layout

```
lockin-service/
├── openapi.yaml                 published contract (generated)
├── app/
│   ├── main.py                  composition root
│   ├── config.py                environment settings
│   ├── interface/               routes.py  auth.py  errors.py  schemas.py
│   ├── domain/                  services.py  models.py  exceptions.py  ports.py  security.py
│   └── data/                    repositories.py  orm.py  database.py  seed.py
├── alembic/                     env.py, versions/001_initial_tables.py, versions/002_add_slot_version.py
├── frontend/                    index.html  style.css  app.js   (test console, served at /app/)
├── tests/                       conftest.py  test_api.py  test_concurrency.py  test_layering.py
├── scripts/                     export_openapi.py  demo_curl.sh
├── test_concurrency.py          HTTP race demonstration
├── Dockerfile  docker-compose.yml  .dockerignore
└── .env.example  requirements.txt  pytest.ini  alembic.ini  .gitignore
```

---

## 11. Known limitations and roadmap

Planned for the final submission (not part of this milestone):
- **Foreign-service integration:** transactional outbox written in the booking transaction, a separate mock notification service, and a background worker with retries, exponential backoff, an idempotency key on the call, and a dead-letter / manual-audit state on permanent failure.
- **Backward-compatible contract change:** optional `blockCount` (1-4 contiguous slots, default 1) on booking.
- **Observability:** `/health/live` and `/health/ready`, structured JSON logs with an `X-Correlation-ID`.
- **Stability:** rate limiting on the booking endpoint.
- **Contract conformance test** of the running service against `openapi.yaml`.
- **Credit ledger:** an append-only record of every credit movement with a reconciliation check.

Current limitations: no HTTPS in local runs (a TLS reverse proxy would provide it), no login rate limiting, no token refresh or revocation, tutors complete sessions without student confirmation, and the Docker Compose path has not yet been re-verified on the final build.
