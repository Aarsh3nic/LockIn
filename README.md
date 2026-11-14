# LockIn - Peer Academic Tutoring Session Booking API

**Company:** LockIn  **Founder:** A-Team  **Course:** SOEN 387, Section F2262
**Checkpoint:** Week 9 milestone (running service: domain + data layers, contended resource protected, JWT auth).

LockIn lets students book 15-minute peer-tutoring sessions using campus credits. It is a back-end
service with a published OpenAPI contract; a tiny HTML front end is included only for testing.

**Tech stack:** Python 3.12, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL (SQLite for zero-setup), PyJWT, pytest, Docker Compose.

## Feature list (milestone scope)

| Area | Implemented |
|---|---|
| Contract | OpenAPI 3.1 (`openapi.yaml`, live Swagger UI at `/docs`), RFC 9457 `problem+json` errors |
| Layers | `interface/` (HTTP) -> `domain/` (business rules) <- `data/` (SQL). Architecture test enforces it |
| Persistence | PostgreSQL or SQLite, Alembic migrations `001` (schema) + `002` (`version` column) |
| Concurrency | Optimistic lock: `UPDATE tutor_slots ... WHERE id=? AND version=? AND status='open'` |
| Auth | JWT bearer tokens; ownership checks in the service layer (IDOR -> 403) |
| Idempotency | `Idempotency-Key` required on book + complete; retry replays the original response |
| Business rules | 24h cancellation rule, credits can't go negative, tutor can't edit/delete a booked slot |

Deliberately **not yet built** (Week 12): notification outbox + worker + mock service, rate limiting,
health checks, correlation-id logging, `blockCount` contract change. See `REMAINING_WORK.md`.

## Quick start (SQLite, no installs besides Python)

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                   # then edit JWT_SECRET (>= 16 chars)
alembic upgrade head                                   # create tables (migrations 001, 002)
python -m app.data.seed                                # demo users + slots (safe to re-run)
uvicorn app.main:app --port 8000
```

Open: Test console http://localhost:8000/ - Swagger UI http://localhost:8000/docs

Demo accounts (password `lockin-demo`, set by `SEED_PASSWORD`): `student_a` ... `student_j`, `tutor_1`, `tutor_2`.

## Run with PostgreSQL

**Option A - Docker Compose (API + Postgres):**
```bash
cp .env.example .env        # set JWT_SECRET
docker compose up --build   # migrates + seeds automatically; API on :8000
```
**Option B - your own Postgres:** create a database, then set in `.env`:
```
DATABASE_URL=postgresql+psycopg2://USER:PASSWORD@localhost:5432/lockin
```
and run the same `alembic upgrade head`, `python -m app.data.seed`, `uvicorn ...` commands.

## Configuration (environment variables only; no secrets in code)

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./lockin.db` | SQLAlchemy URL (SQLite or PostgreSQL) |
| `JWT_SECRET` | *(required, >= 16 chars)* | Token signing key; app refuses to start without it |
| `JWT_EXPIRE_MINUTES` | `60` | Token lifetime |
| `SEED_PASSWORD` | `lockin-demo` | Password of seeded demo accounts |

## Testing

```bash
pytest -q                                   # 25 tests, temp SQLite DB built from the real migrations
TEST_DATABASE_URL=postgresql+psycopg2://lockin:lockin@localhost:5432/lockin_test pytest -q   # on Postgres (empty DB)
python test_concurrency.py                  # needs the server running; 10 simultaneous bookings, 1 slot
python test_concurrency.py http://localhost:8000   # or another URL;  N_REQUESTS=20 for more
python scripts/export_openapi.py --check    # contract file matches the running code
```
**Expected race result:** `1 x 201 Created, 9 x 409 Conflict`, slot `status=booked, version=2`,
exactly 1 credit charged, `RESULT: PASS`.

### Manual scenarios (Swagger UI: log in via `POST /auth/login`, click **Authorize**, paste `accessToken`)

1. **Idempotent booking:** as `student_b`, `POST /slots/s_demo_math1/appointments` with `Idempotency-Key: k1`
   -> 201. Send again with `k1` -> 201 with identical body and header `Idempotent-Replayed: true`, credits charged once.
2. **IDOR defence:** as `student_b`, `DELETE /appointments/a_demo_1` (belongs to `student_a`) -> **403 forbidden**.
3. **24-hour rule:** as `student_a`, `DELETE /appointments/a_demo_soon` (starts in 3h) -> **409 too_late_to_cancel**.
4. **Forged/missing token:** call `GET /users/me/credits` with no token or a made-up one -> **401**.
5. **Tutor guards:** as `tutor_2`, `PATCH /slots/<tutor_1's slot id>` -> 403; editing a booked slot -> 409.

## API summary

| Method & path | Auth | Notes |
|---|---|---|
| `POST /auth/login` | - | returns JWT |
| `GET /slots`, `GET /slots/{id}` | - | filters: `courseCode`, `location`, `startsAfter`, `startsBefore`, `tutorId`, `status` |
| `POST /slots` | tutor | publish a 15-min slot |
| `PATCH /slots/{id}`, `DELETE /slots/{id}` | owning tutor | 409 if already booked |
| `POST /slots/{id}/appointments` | student | **needs `Idempotency-Key`** |
| `POST /appointments/{id}/complete` | owning tutor | **needs `Idempotency-Key`**; +1 credit, +0.25 h |
| `DELETE /appointments/{id}` | owning student | 403 if not owner, 409 if < 24h |
| `GET /users/me/credits`, `GET /users/me/appointments` | any user | caller's own data only |

Error shape: `{"type","title","status","code","detail","instance"}` with stable `code` values:
`slot_already_booked`, `too_late_to_cancel`, `forbidden`, `insufficient_credits`, `idempotency_key_required`, ...

## Project layout

```
app/interface/   routes.py (thin handlers) auth.py (JWT) errors.py (domain error -> HTTP) schemas.py
app/domain/      models.py (entities+rules) services.py (LockInService) exceptions.py ports.py security.py
app/data/        orm.py repositories.py (all SQL) database.py seed.py
app/main.py      composition root;  app/config.py  environment settings
alembic/versions 001_initial_tables.py  002_add_slot_version.py
frontend/        index.html style.css app.js (test console)
tests/           test_api.py test_concurrency.py test_layering.py
```

## How to change things safely

- **Change a business rule** (e.g. cancellation window): edit the constant in `app/domain/models.py`
  (`CANCELLATION_WINDOW`, `BOOKING_COST_CREDITS`) - nothing else.
- **Change the schema:** add a new Alembic file `alembic/versions/003_*.py` (never edit 001/002 after they ran), update `app/data/orm.py`.
- **Change the API:** edit `routes.py`/`schemas.py`, then `python scripts/export_openapi.py` and commit `openapi.yaml`.
- **Reset the database:** SQLite: delete `lockin.db`, rerun migrate + seed. Compose: `docker compose down -v`.

## Security notes

JWT algorithm pinned to HS256 (blocks `alg: none`), tokens require `exp`/`sub`; passwords stored as salted
PBKDF2; login errors don't reveal whether a username exists; `studentId` in a booking body must equal the
token's user; unknown JSON fields are rejected; 500 errors never include a stack trace; `.env` is git-ignored.
The seed password and demo accounts are for local testing only.
