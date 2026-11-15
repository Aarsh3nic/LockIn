# LockIn - Personal Study Guide (do NOT submit this file)

Everything you need to explain, defend and modify the Week 9 milestone. Paths are relative to `lockin-service/`.

---
## i) Short summary of every file

### Root
| File | What it does |
|---|---|
| `openapi.yaml` | The published contract (OpenAPI 3.1), generated from the code by `scripts/export_openapi.py` |
| `alembic.ini`, `alembic/env.py` | Migration tool config; `env.py` reads `DATABASE_URL` from the environment |
| `alembic/versions/001_initial_tables.py` | Creates `users`, `tutor_slots`, `appointments`, `idempotency_records` + indexes + CHECK constraints (credits >= 0) + partial unique index "one live appointment per slot" |
| `alembic/versions/002_add_slot_version.py` | Adds `version` column to `tutor_slots` (the optimistic-lock counter) |
| `test_concurrency.py` | Demo script: 10 threads, 1 slot, same instant -> prints 1x201 + 9x409 |
| `docker-compose.yml`, `Dockerfile` | Run API + Postgres reproducibly |
| `.env.example` | Template for environment config (real `.env` is git-ignored) |
| `requirements.txt`, `pytest.ini`, `.gitignore` | Dependencies, test config, ignore rules |
| `README.md`, `REMAINING_WORK.md` | For the teacher; for continuing the project |

### `app/` (the three layers)
| File | Layer | What it does |
|---|---|---|
| `main.py` | composition root | Builds engine -> session factory -> `LockInService` and attaches it to the app; mounts routes, error handlers, frontend. Only file that knows all 3 layers |
| `config.py` | - | Reads env vars; refuses to start if `JWT_SECRET` is missing/short |
| `interface/routes.py` | 1 Interface | Thin handlers: read request -> call one service method -> return response |
| `interface/auth.py` | 1 Interface | Creates/verifies JWTs; `current_user_id` dependency (the "door") |
| `interface/errors.py` | 1 Interface | The ONLY place domain errors become HTTP statuses; builds RFC 9457 bodies; hides stack traces |
| `interface/schemas.py` | 1 Interface | Pydantic request/response shapes (camelCase JSON), `extra="forbid"` |
| `domain/models.py` | 2 Domain | Dataclasses (User, TutorSlot, Appointment...) + rules that belong to them (`assert_owned_by`, `inside_cancellation_window`, `assert_bookable`) + constants |
| `domain/services.py` | 2 Domain | `LockInService`: every use case (login, list/publish/edit/remove slot, book, cancel, complete) |
| `domain/exceptions.py` | 2 Domain | Error classes with stable `code` (SlotAlreadyBooked, TooLateToCancel, ForbiddenAccess...) |
| `domain/ports.py` | 2 Domain | Interfaces ("Protocols") describing what the domain needs from storage |
| `domain/security.py` | 2 Domain | PBKDF2 password hashing/verification (stdlib only) |
| `data/orm.py` | 3 Data | SQLAlchemy table classes |
| `data/repositories.py` | 3 Data | ALL SQL lives here, including the optimistic-lock `UPDATE ... WHERE version=?`; `SqlAlchemyUnitOfWork` = one DB transaction |
| `data/database.py` | 3 Data | Engine/session factory; SQLite pragmas |
| `data/seed.py` | 3 Data | Demo accounts/slots/appointments |

### Other
`frontend/` (index.html, style.css, app.js): test console that only calls the API. `tests/`: `test_api.py` (HTTP behaviour), `test_concurrency.py` (race in-process), `test_layering.py` (architecture rule).

---
## ii) Roadmap: what is called, and where each concept is handled

### Dependency rule
`Interface -> Domain <- Data`. `routes.py` imports the service, never SQL. `services.py` imports only `ports.py` (interfaces), never SQLAlchemy. `repositories.py` implements those interfaces. `main.py` plugs the real repositories into the service. `tests/test_layering.py` fails if someone breaks this.

### A. Booking a slot - `POST /slots/{id}/appointments` (the key flow)
1. `routes.book_slot` - FastAPI validates path, `Idempotency-Key` header (missing -> 400 via `errors.validation_error`), optional body. `current_user_id` (auth.py) verifies the JWT and returns the user id (bad token -> `AuthError` -> 401).
2. Calls `service.book_slot(user_id, slot_id, key, claimed_student_id)`.
3. `services.book_slot`: validates key (`_valid_key`); **if body `studentId` != token user -> ForbiddenAccess (403)**; then `_book`.
4. `_book` opens ONE unit of work (= one DB transaction) and:
   - loads student; must be role `student` (else 403);
   - **idempotency**: `_replay_from` looks up `(user, key)` in `idempotency_records`. Found with same operation -> return the stored receipt (`replayed=True`, route adds `Idempotent-Replayed: true`). Same key but different operation -> `IdempotencyKeyReused` (422);
   - loads slot, `slot.assert_bookable(now)` (status open? not in past?), checks credits;
   - **optimistic lock**: `uow.slots.reserve(slot.id, slot.version)` -> `repositories.SqlSlotRepository.reserve` runs `UPDATE tutor_slots SET status='booked', version=version+1 WHERE id=? AND version=? AND status='open'`. `rowcount == 0` -> raise `SlotAlreadyBooked` -> transaction rolled back -> 409 `slot_already_booked`;
   - `uow.users.debit_credits` -> atomic `UPDATE users SET credits=credits-1 WHERE id=? AND credits>=1` (can't go negative);
   - adds appointment + idempotency record; `uow.commit()` - booking, payment and key record succeed or fail together.
5. `book_slot` has a safety net: if two requests with the SAME key race and one loses with SlotAlreadyBooked, it looks up the winner's stored receipt and returns that instead of an error.
6. Route converts receipt -> `ReceiptOut` -> 201.

### B. Cancelling - `DELETE /appointments/{id}`
`routes.cancel_appointment` -> `service.cancel_appointment`: load appointment (404 if missing) -> **`appointment.assert_owned_by(user_id)` = IDOR defence (403)** -> must be `confirmed` -> **`slot.inside_cancellation_window(now)` = 24h rule (409 too_late_to_cancel)** -> conditional status update -> `slots.release` (reopen, version+1) -> refund credit -> commit.

### C. Concept -> location table
| Concept | Where |
|---|---|
| Published contract | `openapi.yaml` (generated from routes + schemas), `/docs` |
| Error model (RFC 9457) | `interface/errors.py` (`problem()`), codes in `domain/exceptions.py` |
| Layering | folder structure + `ports.py` + `test_layering.py` |
| Contended resource | `tutor_slots` row; lock in `repositories.reserve/update_if_open/remove_if_open` |
| Why optimistic | contention is bursty, reads shouldn't block; losers get a clean 409 |
| Transactions | `SqlAlchemyUnitOfWork` (rollback unless `commit()` called) |
| Idempotency | `services._replay_from`, `idempotency_records` table, primary key (user_id, key) |
| Authentication | `interface/auth.py` (HS256, `exp`+`sub` required, algorithm pinned) |
| Authorization | `domain/models.py` `assert_owned_by`, called from `services.py` (never in routes) |
| IDOR defence | `Appointment.assert_owned_by` in `cancel_appointment`; random ids (`new_id`) are only secondary |
| 24h rule | `TutorSlot.inside_cancellation_window` + constant `CANCELLATION_WINDOW` |
| Persistence | Postgres/SQLite via SQLAlchemy; migrations 001/002 |
| DB safety nets | CHECK credits>=0; partial unique index one live appointment per slot (migration 001) |
| Config/no secrets | `config.py`, `.env` (git-ignored), `alembic/env.py` |
| No stack traces | generic `Exception` handler in `errors.py` |

### Slot version lifecycle (good to draw on the board)
`open v1` --book--> `booked v2` --cancel--> `open v3` --book--> `booked v4`. Edit/remove also bump the version.

---
## iii) Questions you may be asked (with short answers)

**Contract & interface**
1. *Where is your contract and how is it kept in sync?* `openapi.yaml`, generated from code by `scripts/export_openapi.py`; `--check` fails if stale.
2. *Why `Idempotency-Key`?* Networks retry. Same key => same stored response, no second booking or charge.
3. *What if the same key is used for a different slot?* 422 `idempotency_key_reused` (`_replay_from` compares `operation`).
4. *Why 409 and not 400 for a taken slot?* The request is valid; it conflicts with current resource state.
5. *Why 400 for missing key but 422 for invalid body?* Missing required header = malformed request; validation failure = well-formed but invalid data (mapping in `errors.py`).
6. *What is RFC 9457?* Standard `application/problem+json` error format; we add a stable `code`.
7. *Why does the body contain `studentId` if the token already says who you are?* Proposal contract shows it; we treat it as a claim and reject mismatch (403) - never trust the body over the token.

**Layering**
8. *Show me no business logic in the handler.* `routes.py`: each handler is 1-3 lines calling the service.
9. *How would it survive swapping REST for GraphQL/gRPC?* Only `interface/` changes; `LockInService` untouched.
10. *Why `ports.py`?* Domain depends on abstractions, data implements them (dependency inversion); lets the domain be tested without SQL.
11. *Why a Unit of Work?* One transaction per use case; all-or-nothing.

**Concurrency**
12. *Explain the race.* Two requests read slot open at version 1; both try to book. Without a guard both succeed.
13. *How is it prevented?* Conditional UPDATE with `version` and `status='open'`; DB applies it atomically, so exactly one affects 1 row; loser gets 0 rows -> rollback -> 409.
14. *Why optimistic, not `SELECT ... FOR UPDATE`?* Bursty low-collision workload, reads never block, no held locks; the cost is the loser must retry/see 409. (Pessimistic is a valid answer to the proposal's design question; be ready to compare: simpler to reason about, but holds locks and risks waiting/deadlocks.)
15. *Is version alone enough?* We also check `status='open'` and have a DB unique index (one live appointment per slot) as last line of defence.
16. *Can credits go negative?* No: atomic `WHERE credits >= 1` update plus CHECK constraint.
17. *Does the test prove it?* `test_concurrency.py` (HTTP, 10 requests: 1x201, 9x409, version 2, 1 credit charged) and `tests/test_concurrency.py` (in-process threads).
18. *SQLite vs Postgres behaviour?* Same SQL; SQLite serializes writers (WAL mode), Postgres is truly concurrent; both pass the test.

**Security**
19. *Which attack did you defend?* IDOR on `DELETE /appointments/{id}` - student B with A's id gets 403 (`assert_owned_by`).
20. *Why in the service and not the route?* Rule needs the loaded object; service is the single place all clients pass through.
21. *Forged token?* Wrong signature -> 401; `alg: none` blocked because algorithms are pinned to HS256 (tests cover both).
22. *Token expiry?* `exp` required, 60 min default.
23. *Why 403 not 404 for another user's appointment?* 403 is what the proposal specifies; (trade-off: 404 would hide existence; ids are random anyway).
24. *Passwords?* Salted PBKDF2-SHA256, constant-time compare; same error for unknown user/wrong password.
25. *Secrets?* Only environment variables; app refuses to start without `JWT_SECRET`; `.env` ignored by git.
26. *Malicious input?* Pydantic validation (422), `extra="forbid"`, regex for course code, length limits, parameterized SQL via SQLAlchemy (no injection).

**Persistence / ops**
27. *Why two migrations and what's in them?* 001 base schema; 002 adds `version`. Ordered, reversible (`downgrade`).
28. *Does data survive restart?* Yes - stored in DB (verified by restarting the server and logging in again; compose uses a volume).
29. *What is deferred?* Outbox/foreign service, rate limit, health checks, correlation ids, `blockCount` - see `REMAINING_WORK.md`.

**Likely live changes** (practice these)
- Change cancellation window to 12h: `CANCELLATION_WINDOW` in `domain/models.py`.
- Booking costs 2 credits: `BOOKING_COST_CREDITS`.
- Add a field to a response (e.g. `tutorName` to `ReceiptOut`): `schemas.py` + `receipt_out` (+ receipt data if not available).
- Tighten authorization: e.g. tutors can't see others' bookings - check `list_my_appointments`.
- Return 404 instead of 403 for foreign appointments: change `assert_owned_by` to raise `AppointmentNotFound`.
- Remove the `version` check and run `test_concurrency.py` to see the race appear (then restore!). Remove `AND version = ...` in `reserve` - note `status='open'` alone still protects; to show a failure you may also need a read-then-write without status check.

---
## iv) Testing and integrating with PostgreSQL (step by step)

### Option 1: Docker (easiest)
```bash
cp .env.example .env            # set JWT_SECRET
docker compose up --build       # starts postgres:16 + API; migrates and seeds automatically
python test_concurrency.py      # from another terminal (needs: pip install requests)
docker compose down -v          # stop and wipe data
```
(Docker files were not executed in my build environment; if compose fails, send me the error.)

### Option 2: Postgres installed locally
1. Install PostgreSQL (Windows/macOS installer or `brew install postgresql`). Start it.
2. Create user + database:
```sql
-- psql -U postgres
CREATE USER lockin WITH PASSWORD 'lockin';
CREATE DATABASE lockin OWNER lockin;
CREATE DATABASE lockin_test OWNER lockin;   -- optional, for pytest
```
3. In `.env`: `DATABASE_URL=postgresql+psycopg2://lockin:lockin@localhost:5432/lockin`
4. `alembic upgrade head` -> creates tables (check with `psql -U lockin -d lockin -c "\dt"`; also `SELECT * FROM alembic_version;` should show `002`).
5. `python -m app.data.seed`
6. `uvicorn app.main:app --port 8000`, then `python test_concurrency.py` -> expect PASS.
7. Run the unit suite on Postgres: `TEST_DATABASE_URL=postgresql+psycopg2://lockin:lockin@localhost:5432/lockin_test pytest -q`
8. Prove persistence: stop and restart uvicorn, log in again, balances unchanged; inspect rows: `SELECT id,status,version FROM tutor_slots;` after the race test -> one `booked` row with `version=2`.

### Things to verify before the demo
- `pytest -q` -> 25 passed; `python scripts/export_openapi.py --check` -> up to date.
- Fresh DB each rehearsal: delete `lockin.db` (or `docker compose down -v`), `alembic upgrade head`, seed. NOTE: seed slots are dated relative to "now" so they never go stale; the "soon" appointment (3h ahead) is what demonstrates the 24h rule.
- Common problems: `JWT_SECRET ... too short` -> edit `.env`; `connection refused` -> Postgres not running / wrong port; `relation does not exist` -> forgot `alembic upgrade head`; `password authentication failed` -> wrong URL credentials.

### 5-minute demo script
1. `/docs` + show `openapi.yaml`; open `routes.py` (thin) and `services.py` (rules).
2. Login as `student_b`, Authorize, book `s_demo_math1` with key `k1`, execute again -> replay header.
3. As `student_b`: `DELETE /appointments/a_demo_1` -> 403. (Optional: as `student_a` `a_demo_soon` -> 409.)
4. `python test_concurrency.py` -> 1x201 + 9x409, version 2.
