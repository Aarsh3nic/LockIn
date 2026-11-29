# LockIn: Peer Academic Tutoring Session Booking API

| | |
|---|---|
| **Company** | LockIn |
| **Founder** | A-Team (solo founder) |
| **Course** | SOEN 387, Web-Based Enterprise Application Design, Section F2262, Fall 2026 |
| **Version** | API v1.1 (final submission, tag `final`) |

LockIn is a back-end service for booking 15-minute peer-tutoring sessions paid with campus credits. Tutors publish time slots, students book them, and when a session is completed the credit moves from the student to the tutor. Every credit movement is recorded in an auditable ledger. Booking confirmations and cancellations are delivered to an external notification provider by a background worker, so a slow or failing provider never affects a booking. The service is consumed over HTTP through a published OpenAPI contract. A small HTML console is included for testing only.

**Tech stack:** Python 3.12+, FastAPI, Pydantic 2, SQLAlchemy 2, Alembic, PostgreSQL 16+ (SQLite supported for zero-setup runs), PyJWT, requests, jsonschema, pytest, Docker Compose.

---

## Contents
1. [Feature list](#1-feature-list)
2. [Quick start](#2-quick-start) (Docker · SQLite · local PostgreSQL)
3. [Configuration](#3-configuration)
4. [How to test](#4-how-to-test)
5. [API summary and error model](#5-api-summary-and-error-model)
6. [Architecture](#6-architecture)
7. [Data model, migrations and concurrency](#7-data-model-migrations-and-concurrency)
8. [Foreign-service integration and failure handling](#8-foreign-service-integration-and-failure-handling)
9. [Observability and stability](#9-observability-and-stability)
10. [Security](#10-security)
11. [How to change things](#11-how-to-change-things)
12. [Project layout](#12-project-layout)
13. [Known limitations](#13-known-limitations)

---

## 1. Feature list

| Area | What is implemented |
|---|---|
| Contract | OpenAPI 3.1 file `openapi.yaml`, generated from the code (Swagger UI at `/docs`). RFC 9457 `application/problem+json` errors with a stable `code`. |
| Contract conformance | `scripts/check_contract.py` validates a running service against `openapi.yaml` (path, status, media type, JSON Schema). The test suite validates every response it produces the same way. |
| Backward-compatible change | v1.1 adds an optional `blockCount` (1-4) to booking; responses only gain fields. v1.0 clients are unaffected (see §5). |
| Layering | `app/interface` (HTTP) → `app/domain` (business rules) ← `app/data` (SQL, HTTP adapter). The domain depends only on abstract ports; architecture tests enforce it. |
| Contended resource | A tutor slot can be booked by exactly one student: optimistic locking with a `version` column; blocks of slots are all-or-nothing. |
| Tutor schedule rules | A tutor's slots cannot overlap; back-to-back slots must be in the same room (a room change needs a 15-minute break); at most 4 slots (1 hour) in a row. Checked on publish and edit: 409 `schedule_conflict`. |
| Idempotency | `Idempotency-Key` required on booking and completion; a retry replays the original response and never charges twice. |
| Authentication / authorization | JWT (HS256) bearer tokens; ownership and role checks in the service layer. |
| Credit ledger | Append-only `credit_transactions`: every hold, refund, release and allocation, written in the same transaction as the balance change. `GET /users/me/credits/history`; `scripts/show_ledger.py --check` reconciles ledger and balances. |
| Foreign integration | Transactional outbox → background worker → external mock notification provider. Retries with exponential backoff and jitter, an idempotency key on every call, a dead-letter table and a manual requeue step. |
| Observability | `/health/live`, `/health/ready`; JSON logs with an `X-Correlation-ID` that follows a booking from the request to the outbox, the worker and the provider. |
| Stability | Per-user token-bucket rate limit on booking (429 + `Retry-After`); timeout, retry and backoff on the foreign call. |
| Persistence | PostgreSQL or SQLite; four ordered Alembic migrations; data survives restarts. |
| Deployment | Configuration from the environment only; Docker image with `HEALTHCHECK`, non-root, no debug; Compose runs API, worker, mock provider and PostgreSQL. |
| Tests | 76 pytest tests, an HTTP race script, a contract checker, and two demo scripts. |

---

## 2. Quick start

Demo accounts (password `lockin-demo`): `student_a` … `student_j` (students, 10 credits; `student_a` has 8 and two bookings), `tutor_1`, `tutor_2`.

### Option 1: Docker Compose (recommended: everything, on PostgreSQL)
```bash
cp .env.example .env          # set JWT_SECRET to a random string of 32+ characters
docker compose up --build     # db → api (migrate + seed) → worker; mock provider on :9000
```
| URL | What |
|---|---|
| http://localhost:8000/ | Test console |
| http://localhost:8000/docs | Swagger UI |
| http://localhost:8000/health/ready | Readiness |
| http://localhost:9000/notifications | What the external provider has received |

Stop with `docker compose down` (keeps data) or `docker compose down -v` (wipes it).

### Option 2: Local Python + SQLite (no database install)
```bash
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                     # set JWT_SECRET (32+ chars)
alembic upgrade head                                     # migrations 001-004
python -m app.data.seed
uvicorn app.main:app --port 8000                         # terminal 1: API
uvicorn mock_notifier.app:app --port 9000                # terminal 2: external provider (optional)
python -m app.worker                                     # terminal 3: outbox worker (optional)
```
Bookings work without terminals 2 and 3; notifications then wait in the outbox until the worker runs.

### Option 3: Local PostgreSQL
```sql
-- psql -h localhost -U postgres
CREATE USER lockin WITH PASSWORD 'lockin';
CREATE DATABASE lockin OWNER lockin;
CREATE DATABASE lockin_test OWNER lockin;     -- optional: run the tests on PostgreSQL
```
Set `DATABASE_URL=postgresql+psycopg2://lockin:lockin@localhost:5432/lockin` in `.env` (comment out the SQLite line), then follow Option 2 from `alembic upgrade head`.

---

## 3. Configuration

All configuration comes from environment variables (no secrets in code); `.env` is loaded for convenience and is git-ignored.

| Variable | Default | Used by | Meaning |
|---|---|---|---|
| `DATABASE_URL` | `sqlite:///./lockin.db` | API, worker, Alembic, scripts | SQLAlchemy URL |
| `JWT_SECRET` | *required, ≥16 chars (32+ recommended)* | API | Token signing key; the API refuses to start without it |
| `JWT_EXPIRE_MINUTES` | `60` | API | Token lifetime |
| `SEED_PASSWORD` | `lockin-demo` | seed | Password of the demo accounts |
| `BOOKING_RATE_PER_MINUTE` / `BOOKING_RATE_BURST` | `30` / `10` | API | Per-user booking rate limit (token bucket) |
| `LOG_LEVEL` | `INFO` | API, worker | JSON log verbosity |
| `NOTIFIER_URL` | `http://localhost:9000` | worker | External notification provider |
| `NOTIFIER_TIMEOUT_SECONDS` | `2` | worker | Timeout per call |
| `NOTIFY_MAX_ATTEMPTS` | `5` | worker | Attempts before dead-lettering |
| `NOTIFY_BACKOFF_SECONDS` / `NOTIFY_MAX_BACKOFF_SECONDS` | `2` / `60` | worker | Exponential backoff base / cap |
| `WORKER_POLL_SECONDS` | `1` | worker | Outbox polling interval |
| `MOCK_MODE` | `ok` | mock provider | Initial failure mode |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | `lockin` | Compose | Database container |
| `TEST_DATABASE_URL` | *unset* | tests | Run the suite on this (empty) database |

---

## 4. How to test

### 4.1 Automated
```bash
pytest -q                                          # 76 tests on a temp SQLite DB built by the real migrations
TEST_DATABASE_URL=postgresql+psycopg2://lockin:lockin@localhost:5432/lockin_test pytest -q   # same on PostgreSQL (empty DB)
python scripts/export_openapi.py --check           # openapi.yaml matches the code
```
| File | Covers |
|---|---|
| `test_api.py` (21) | auth (bad password, missing/forged/`alg:none` tokens), validation, booking, idempotency, double booking, IDOR, 24 h rule, refunds, tutor ownership, completion |
| `test_concurrency.py` (2) | 10 threads on one slot: exactly one wins; same-key retry storm: one booking |
| `test_block_booking.py` (8) | v1.1 `blockCount`: old response shape kept, contiguity, all-or-nothing rollback, replay, overlapping-block race |
| `test_schedule.py` (7) | tutor schedule rules: overlap, room change needs a break, max 4 in a row, removed slots and other tutors don't count, edits checked too |
| `test_ledger.py` (9) | one ledger row per movement, none on replay or failure, history isolation |
| `test_outbox.py` (11) | outbox written in the booking transaction, delivery, backoff timing, dead letter, requeue, exclusive claim, HTTP adapter against the mock provider |
| `test_observability.py` (8) | liveness, readiness (503 when the DB is down), correlation id end to end, JSON log format |
| `test_rate_limit.py` (3) | token bucket refill, 429 + `Retry-After`, per-user isolation |
| `test_layering.py` (3) | domain imports no web/DB/HTTP-client code; routes don't import the data layer; mock provider shares no code |
| `test_zz_ledger_audit.py` (1) | after the whole suite: every balance equals its ledger |
| `test_zz_contract.py` (3) | every response the suite produced conforms to `openapi.yaml`; every operation was exercised; the validator rejects bad responses |

### 4.2 Against a running service
```bash
python test_concurrency.py [http://localhost:8000]    # race demo: expect 1 x 201, 9 x 409, version 2, 1 credit charged
python scripts/check_contract.py [http://localhost:8000]   # conformance: expect "service conforms to openapi.yaml"
bash scripts/demo_curl.sh [http://localhost:8000]     # 16 curl scenarios with the expected result in each heading
bash scripts/demo_failure.sh                          # provider outage → retries → dead letter → requeue; 401/403/429
python scripts/show_ledger.py --user student_a        # a user's ledger
python scripts/show_ledger.py --check                 # reconcile all balances (exit 1 on mismatch)
python scripts/outbox.py [--dead | --requeue ID]      # outbox status, dead letters, manual requeue
```
With Docker, run the database scripts inside the API container, e.g. `docker compose exec api python scripts/outbox.py --dead`, and run `demo_failure.sh` with `OUTBOX="docker compose exec -T api python scripts/outbox.py"`. The demo scripts expect a freshly seeded database (reset below).

### 4.3 Manual scenarios (curl)
```bash
B=http://localhost:8000
login(){ curl -s -X POST $B/auth/login -H 'Content-Type: application/json' \
  -d "{\"username\":\"$1\",\"password\":\"lockin-demo\"}" | python3 -c 'import sys,json;print(json.load(sys.stdin)["accessToken"])'; }
A=$(login student_a); SB=$(login student_b)
```
| Scenario | Command | Expected |
|---|---|---|
| Idempotent booking | `curl -i -X POST $B/slots/s_demo_math1/appointments -H "Authorization: Bearer $SB" -H "Idempotency-Key: k1"` (twice) | 201, then the same 201 with `Idempotent-Replayed: true` |
| v1.1 block booking | `... /slots/s_demo_math1/appointments ... -H 'Content-Type: application/json' -d '{"blockCount":2}'` (fresh DB) | 201, `blockCount: 2`, 2 credits charged |
| Double booking | another student, same slot | 409 `slot_already_booked` |
| IDOR | `curl -X DELETE $B/appointments/a_demo_1 -H "Authorization: Bearer $SB"` | 403 `forbidden` |
| 24 h rule | `curl -X DELETE $B/appointments/a_demo_soon -H "Authorization: Bearer $A"` | 409 `too_late_to_cancel` |
| No / forged token | `curl $B/users/me/credits` | 401 |
| Ledger | `curl $B/users/me/credits/history -H "Authorization: Bearer $A"` | allocation +10, hold −1, hold −1 |
| Provider outage | `curl -X POST localhost:9000/control -H 'Content-Type: application/json' -d '{"mode":"fail"}'`, then book | booking 201; worker retries, then dead-letters |
| Trace a request | add `-H "X-Correlation-ID: demo-1"` | same id in the response header, error bodies, API and worker logs, and at the provider |

Provider modes (`POST :9000/control`): `ok`, `fail` (503), `flaky` (`{"mode":"flaky","failures":2}`), `slow` (`{"mode":"slow","delaySeconds":5}` → client timeout → retry → duplicate suppressed), `reject` (400 → dead-lettered immediately).

### Reset
| Database | Reset |
|---|---|
| SQLite | `rm -f lockin.db lockin.db-wal lockin.db-shm && alembic upgrade head && python -m app.data.seed` |
| PostgreSQL | `alembic downgrade base && alembic upgrade head && python -m app.data.seed` |
| Docker | `docker compose down -v && docker compose up --build` |

Seed slot times are relative to the seed time; reseed before a demo so `a_demo_soon` is still within 24 hours.

---

## 5. API summary and error model

| Method & path | Auth | Description |
|---|---|---|
| `POST /auth/login` | none | `{accessToken, tokenType, expiresIn, userId, displayName, role}` |
| `GET /slots` | none | Filters: `courseCode`, `location`, `startsAfter`, `startsBefore`, `tutorId`, `status` (`open`, `booked`, `all`) |
| `GET /slots/{id}` | none | One slot (with `version`) |
| `POST /slots` | tutor | Publish a 15-minute slot → 201 |
| `PATCH /slots/{id}` / `DELETE /slots/{id}` | owning tutor | Edit / remove an open slot (409 if booked) |
| `POST /slots/{id}/appointments` | student | Book. **`Idempotency-Key` required.** Body (optional): `{studentId?, blockCount?}` → 201 receipt. Rate limited (429). |
| `POST /appointments/{id}/complete` | the slot's tutor | **`Idempotency-Key` required.** Credit released to the tutor, +0.25 h |
| `DELETE /appointments/{id}` | owning student | Cancel ≥ 24 h before the start: refund, slot reopened |
| `GET /users/me/credits` | any | Balance and hours |
| `GET /users/me/credits/history` | any | Own ledger, newest first (`limit` 1-200) |
| `GET /users/me/appointments` | any | Student: own bookings; tutor: bookings on own slots |
| `GET /health/live`, `GET /health/ready` | none | Liveness; readiness (503 if the database is unreachable) |

**Backward-compatible change (v1.0 → v1.1).** `BookingRequest` gained an optional `blockCount` (default 1) that books the slot plus the next `blockCount − 1` contiguous slots (same tutor, course and room) in one transaction and charges `blockCount` credits. `ReceiptOut` gained `blockCount`, `appointmentIds` and `slotIds`; every v1.0 field is unchanged. A v1.0 client that sends no body gets exactly the v1.0 behaviour, and idempotency records stored before the change still replay. This is tested in `test_block_booking.py` and in every pre-existing test, which runs unchanged.

**Errors** (`Content-Type: application/problem+json`):
```json
{"type": "https://lockin.example/problems/slot-already-booked", "title": "Slot already booked",
 "status": 409, "code": "slot_already_booked", "detail": "Slot already booked",
 "instance": "/slots/s_demo_math1/appointments", "correlationId": "3f2c..."}
```
| Status | `code` values |
|---|---|
| 400 | `idempotency_key_required` |
| 401 | `unauthorized`, `invalid_credentials` |
| 403 | `forbidden` |
| 404 | `slot_not_found`, `appointment_not_found`, `not_found` |
| 409 | `slot_already_booked`, `schedule_conflict`, `block_unavailable`, `slot_in_past`, `too_late_to_cancel`, `insufficient_credits`, `invalid_appointment_state` |
| 422 | `validation_error` (with `errors`), `idempotency_key_reused` |
| 429 | `rate_limited` (+ `Retry-After`) |
| 500 / 503 | `internal_error` (never a stack trace) / `not_ready` |

---

## 6. Architecture

```
                 HTTP clients (test console, curl, other programs)
                                   │
  ┌──────────────────────── app/interface ─────────────────────────────┐
  │ routes.py (thin) · auth.py (JWT) · schemas.py · errors.py          │
  │ middleware.py (correlation id) · rate_limit.py · openapi.py        │
  └───────────────────────────────┬────────────────────────────────────┘
                                  │ calls
  ┌───────────────────────────────▼──────────── app/domain ────────────┐
  │ services.py  LockInService (all business rules, one UoW each)      │
  │ relay.py     OutboxRelay (delivery, retry/backoff, dead letter)    │
  │ models.py · exceptions.py · security.py · ports.py (interfaces)    │
  └───────────────────────────────▲────────────────────────────────────┘
                                  │ implements ports
  ┌───────────────────────────────┴──────────── app/data ──────────────┐
  │ repositories.py (all SQL, optimistic lock, UoW) · notifier.py      │
  │ orm.py · database.py · seed.py                                     │
  └─────────┬──────────────────────────────────────────┬───────────────┘
            ▼                                          ▼ HTTP + Idempotency-Key
   PostgreSQL / SQLite                     mock_notifier (separate service,
   users · tutor_slots · appointments      not ours): POST /notify
   idempotency_records · credit_transactions
   outbox · dead_letters
            ▲
            └── app/worker.py (background process): polls outbox → OutboxRelay
```
- **Dependency rule:** Interface → Domain ← Data. `app/main.py` (API) and `app/worker.py` (worker) are the composition roots that plug concrete adapters into the domain.
- **Handlers only translate**; every business rule is in `LockInService`. Replacing REST with another interface style would only touch `app/interface/`.
- **Patterns:** Service Layer, Domain Model, Repository, Data Mapper, Unit of Work, Optimistic Offline Lock, Transactional Outbox, Idempotent Receiver.

---

## 7. Data model, migrations and concurrency

| Migration | Adds |
|---|---|
| `001_initial_tables` | `users` (`CHECK credits >= 0`), `tutor_slots`, `appointments` (partial unique index: one live appointment per slot), `idempotency_records` |
| `002_add_slot_version` | `tutor_slots.version` (optimistic-lock counter) |
| `003_credit_ledger` | `credit_transactions` (signed `amount`, `reason`, `balance_after`, integer id = total order) + opening-balance backfill |
| `004_outbox_dead_letter` | `outbox` (event, payload, unique idempotency key, status, attempts, next attempt, correlation id) and `dead_letters` |

All four have `downgrade()`. `alembic current`, `alembic history` and `alembic downgrade -1` work as usual.

**The race and its prevention.** Two students read the same slot as `open, version 1`. Booking runs in one transaction:
```sql
UPDATE tutor_slots SET status='booked', version=version+1
 WHERE id=:id AND version=:expected AND status='open';     -- 1 row = won, 0 rows = lost → rollback → 409
UPDATE users SET credits=credits-:n WHERE id=:student AND credits>=:n;
INSERT appointments, credit_transactions, outbox, idempotency_records;  COMMIT;
```
The database applies the conditional UPDATE atomically; under PostgreSQL READ COMMITTED the second writer waits on the row lock, re-evaluates the WHERE against the committed row and matches nothing. A block booking repeats the guarded UPDATE for every slot in the block; losing any one rolls back all of them. **Optimistic** locking was chosen because contention is short and bursty, browsing must never block, and no lock is held across a request; the loser gets an immediate, clean 409. The `CHECK` constraint and the partial unique index are database-level safety nets.

---

## 8. Foreign-service integration and failure handling

The external provider (`mock_notifier/`) is a separate service that shares no code with LockIn. It can be switched to fail, time out, be flaky, or reject requests.

1. **Off the critical path.** Booking and cancellation insert an `outbox` row in the same transaction as the business change. No network call happens inside the request, so the event exists if and only if the booking committed.
2. **Delivery.** `app/worker.py` polls due rows. `OutboxRelay` first *claims* a row with a conditional UPDATE (attempts N → N+1, lease 30 s), then calls the provider **outside any DB transaction** with a 2 s timeout, then records the outcome in a second short transaction.
3. **Safe to retry.** Every call carries `Idempotency-Key: <EVENT>:<appointmentId>`; the provider acknowledges duplicates without delivering twice. If the worker crashes after the call, the lease expires and the retry is de-duplicated.
4. **Retries.** Timeouts, connection errors, 5xx, 408 and 429 are transient: retried after `2 s × 2^(attempt−1)` (capped at 60 s, with 50-100 % jitter).
5. **When it ultimately fails** (other 4xx, or 5 attempts): the row becomes `dead` and is copied to `dead_letters` with `audit_status = FAILED_MANUAL_AUDIT`. The booking is **not** rolled back, since a missing reminder is not a reason to take a student's session away. An operator inspects `scripts/outbox.py --dead` and re-drives a message with `--requeue ID` (status `REQUEUED`).

---

## 9. Observability and stability

- **Health:** `GET /health/live` (process up) and `GET /health/ready` (database reachable, else 503 `not_ready`). The Docker `HEALTHCHECK` probes readiness, and the worker starts only once the API is healthy.
- **Structured logs:** one JSON object per line from the API (`lockin.http`, one line per request with method, path, status and duration) and the worker (`lockin.relay`, one line per delivery attempt). Request bodies are never logged.
- **Correlation id:** taken from `X-Correlation-ID` (validated) or generated. It is returned in the response header and error bodies, stored on the outbox row, restored by the worker, and sent to the provider.
- **Rate limit:** a per-user token bucket on `POST /slots/{id}/appointments` (burst 10, 30/min) returns 429 `rate_limited` with `Retry-After`.
- **Timeout + retry with backoff** on the foreign call (§8).

---

## 10. Security

- **Authentication:** JWT HS256 signed with `JWT_SECRET`; algorithm pinned (rejects `alg: none`); `exp` and `sub` required; missing, forged or expired tokens return 401.
- **Authorization in the service layer:** identity comes only from the token; ownership (`assert_owned_by`) and roles (reloaded from the database, never trusted from the token) are checked in `LockInService`. Personal data endpoints have no user id parameter.
- **Attack defended and demonstrated:** IDOR on `DELETE /appointments/{id}`. Another student's appointment id returns 403 and changes nothing. A `studentId` in the booking body that differs from the token also returns 403.
- **Replay:** idempotency keys make retried bookings and completions return the original result.
- **Abuse:** per-user booking rate limit.
- **Passwords:** salted PBKDF2-HMAC-SHA256 (120 000 iterations), constant-time comparison, the same error for an unknown user or a wrong password.
- **Input:** typed models with length limits; unknown JSON fields rejected; parameterised SQL; correlation ids validated before they reach logs; validation errors never echo input; unexpected errors return a generic 500 without a stack trace.
- **Secrets:** environment only; `.env` is git- and docker-ignored; the API and Compose refuse to start without `JWT_SECRET`.

---

## 11. How to change things

| Change | Where |
|---|---|
| Business numbers | `app/domain/models.py`: `CANCELLATION_WINDOW`, `BOOKING_COST_CREDITS`, `SLOT_MINUTES`, `MAX_BLOCK_COUNT` |
| A business rule | `app/domain/services.py` or the entity in `models.py`; never `routes.py` |
| A new error | Subclass `DomainError` in `exceptions.py`, map its status in `app/interface/errors.py` |
| A response field / endpoint | `schemas.py` + `routes.py`, then `python scripts/export_openapi.py` (the contract tests will flag drift) |
| SQL | `app/data/repositories.py` (and the port in `app/domain/ports.py`) |
| Schema | New `alembic/versions/005_*.py` with `down_revision = "004"`, mirror in `orm.py`; never edit 001-004 |
| Retry policy | `NOTIFY_*` env vars, or `OutboxRelay.backoff` in `app/domain/relay.py` |

After any change run `pytest -q`, `python scripts/export_openapi.py --check`, `python test_concurrency.py` and `python scripts/check_contract.py`.

---

## 12. Project layout

```
lockin-service/
├── openapi.yaml                  published contract (generated, v1.1)
├── app/
│   ├── main.py  worker.py        composition roots: API, outbox worker
│   ├── config.py  context.py  logging_config.py
│   ├── interface/                routes  auth  schemas  errors  middleware  rate_limit  openapi
│   ├── domain/                   services  relay  models  exceptions  ports  security
│   └── data/                     repositories  notifier  orm  database  seed
├── mock_notifier/app.py          external notification provider (separate service)
├── alembic/versions/             001 … 004
├── frontend/                     test console (/app/)
├── tests/                        76 tests (see §4.1)
├── scripts/                      export_openapi  check_contract  show_ledger  outbox  demo_curl.sh  demo_failure.sh
├── test_concurrency.py           HTTP race demonstration
└── Dockerfile  docker-compose.yml  .env.example  requirements.txt  alembic.ini  pytest.ini
```

---

## 13. Known limitations

- No TLS in local runs (a reverse proxy would terminate HTTPS); no refresh tokens or token revocation; no login throttling (only booking is rate-limited).
- The rate limiter keeps its state in process memory, so each API replica limits independently (a shared store such as Redis would fix this).
- "Append-only" for the ledger is enforced by the application, not by a database trigger.
- The tutor schedule check reads the tutor's nearby slots, then inserts. Two publishes by the same tutor at the same instant could both pass (a per-tutor lock would fix this). It is not the contended resource: booking is.
- A tutor completes a session alone; there is no student confirmation or dispute window yet.
- Outbox and idempotency rows are never purged (a retention job would be needed in production).
- The notification provider is a mock; a real email/SMS provider would replace `mock_notifier` behind the same `Notifier` port.
