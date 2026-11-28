# LockIn: Personal Study Guide (do NOT submit)

Your private guide for explaining, defending and changing the code. Paths are relative to the repo root.
Last checked against the code on 2026-11-28: 25 tests pass, `openapi.yaml` is up to date, `scripts/demo_curl.sh` and `test_concurrency.py` pass on SQLite.

Contents
- [0. The 60-second picture](#0-the-60-second-picture)
- [i) Short summary of every file](#i-short-summary-of-every-file)
- [ii) Detailed roadmap: what calls what, and where each concept lives](#ii-detailed-roadmap)
- [iii) Questions you may be asked (conceptual + coding + live changes)](#iii-questions-you-may-be-asked)
- [iv) Testing: SQLite, local PostgreSQL, Docker, curl, Swagger, UI](#iv-testing-step-by-step)
- [v) Submission checklist](#v-submission-checklist)

---

## 0. The 60-second picture

LockIn is a REST API. Students book 15-minute tutoring slots with campus credits; tutors publish slots and mark sessions complete, which transfers the credit to them.

```
HTTP request
   │
   ▼
app/interface/  ── routes.py (thin) · auth.py (JWT = who are you?) · schemas.py (JSON shapes) · errors.py (error → HTTP)
   │  calls ONE method on
   ▼
app/domain/     ── services.py LockInService (every business rule) · models.py (entities + small rules)
   │  talks only to abstract ports.py (UnitOfWork, repositories)
   ▼
app/data/       ── repositories.py (ALL SQL, incl. the optimistic lock) · orm.py (tables) · database.py (engine)
   │
   ▼
SQLite or PostgreSQL  (schema built by alembic/versions/001 + 002)
```

`app/main.py` is the only file that knows all three layers. It builds the real `SqlAlchemyUnitOfWork` and hands it to `LockInService`.

The three claims you must be able to prove live:
1. **No double booking.** `UPDATE ... WHERE id=? AND version=? AND status='open'`; run `python test_concurrency.py`.
2. **No double charge.** `Idempotency-Key` gives the same response again on retry, with one booking and one debit.
3. **Nobody touches another user's data.** Ownership checks in the service; demo: `DELETE /appointments/a_demo_1` as `student_b` returns 403.

---

## i) Short summary of every file

### Root
| File | What it is |
|---|---|
| `openapi.yaml` | The published contract (OpenAPI 3.1). **Generated** from the code by `scripts/export_openapi.py`; never hand-edit. |
| `alembic.ini` | Alembic config. Deliberately has **no** database URL. |
| `alembic/env.py` | Alembic runtime. Reads `DATABASE_URL` via `app.config.get_database_url()`. |
| `alembic/versions/001_initial_tables.py` | Creates `users`, `tutor_slots`, `appointments`, `idempotency_records`, indexes, CHECK constraints, and the partial unique index "one live appointment per slot". |
| `alembic/versions/002_add_slot_version.py` | Adds `tutor_slots.version` (the optimistic-lock counter). |
| `test_concurrency.py` | HTTP race demo: N students book one fresh slot at the same instant. Expects 1×201 + (N-1)×409. |
| `scripts/export_openapi.py` | Writes `openapi.yaml`; `--check` fails if it is stale. |
| `scripts/demo_curl.sh` | 16-step curl walkthrough of every milestone scenario (needs a freshly seeded DB). |
| `Dockerfile` | Python 3.12 slim image, non-root user; runs migrate, then seed, then uvicorn (no reload/debug). |
| `docker-compose.yml` | `db` (postgres:16 + volume + healthcheck) and `api` (built from Dockerfile, port 8000). |
| `.env.example` | Template for `.env`. The real `.env` is git-ignored. |
| `requirements.txt` | Dependencies (FastAPI, SQLAlchemy 2, Alembic, psycopg2, PyJWT, dotenv, PyYAML, requests, pytest, httpx). |
| `pytest.ini` | `testpaths = tests`; hides deprecation warnings. |
| `.gitignore` / `.dockerignore` | Keep `.env`, `*.db`, venvs, caches (and `Proposal Files/`) out of git / the image. |
| `README.md` | For the teacher/tester. |
| `REMAINING_WORK.md` | What is left for the final submission. |
| `PERSONAL_GUIDE.md` | This file. |

### `app/`
| File | Layer | What it is |
|---|---|---|
| `main.py` | composition root | `create_app()` builds engine, session factory, `LockInService`, routes, error handlers, and mounts the frontend at `/app`. |
| `config.py` | config | Reads env vars; refuses to start if `JWT_SECRET` is missing or shorter than 16 characters. |
| `interface/routes.py` | Interface | One thin handler per endpoint: parse the request, call one service method, shape the response. |
| `interface/auth.py` | Interface | Creates and verifies JWTs; `current_user_id` dependency (authentication = "the door"). |
| `interface/errors.py` | Interface | The **only** mapping from domain errors to HTTP status codes; RFC 9457 bodies; hides stack traces. |
| `interface/schemas.py` | Interface | Pydantic request/response models (camelCase JSON, unknown fields rejected) plus converters from domain objects. |
| `domain/models.py` | Domain | Dataclasses (`User`, `TutorSlot`, `Appointment`, ...), enums, business constants, entity-level rules. |
| `domain/services.py` | Domain | `LockInService`: every use case (login, slots, book, cancel, complete, listings). |
| `domain/exceptions.py` | Domain | Error classes with a stable `code` and `title`; no HTTP knowledge. |
| `domain/ports.py` | Domain | `Protocol` interfaces the domain needs (repositories, unit of work). |
| `domain/security.py` | Domain | PBKDF2 password hashing and verification (stdlib only). |
| `data/orm.py` | Data | SQLAlchemy table classes (mirror of the migrations). |
| `data/repositories.py` | Data | **All SQL.** Implements the ports; the conditional UPDATEs (optimistic lock); `SqlAlchemyUnitOfWork`. |
| `data/database.py` | Data | `make_engine` (SQLite pragmas: WAL, foreign keys) and `make_session_factory`. |
| `data/seed.py` | Data | Demo users, slots and appointments. Does nothing if users already exist. |
| `*/__init__.py` | - | Empty; mark folders as Python packages so `from app.domain...` imports work. |

### `frontend/` (test console only, served at `/app/`)
| File | What it is |
|---|---|
| `index.html` | Login panel; app panel with balance, tutor "publish slot" form, slot list with course filter, "my appointments". |
| `style.css` | Minimal styling. |
| `app.js` | Calls the API with `fetch`. Keeps the token in `sessionStorage`; generates a fresh `Idempotency-Key` (`crypto.randomUUID`) per click; shows `problem+json` errors. Contains no business rules. |

### `tests/`
| File | What it proves |
|---|---|
| `conftest.py` | Builds a throw-away DB **with the real Alembic migrations + real seed**, then a FastAPI `TestClient`. `TEST_DATABASE_URL` switches it to Postgres. |
| `test_api.py` | 21 HTTP-level tests: auth (bad password, no token, forged, `alg:none`), validation, booking, idempotency, IDOR, 24h rule, refunds, tutor guards, completion, 404 format. |
| `test_concurrency.py` | 2 in-process race tests: 10 students on 1 slot (exactly 1 wins); 6 retries with the same key (1 booking, all get the same receipt). |
| `test_layering.py` | 2 architecture tests: the domain imports no FastAPI/SQLAlchemy/pydantic/jwt/alembic; routes don't import the data layer. |

---

## ii) Detailed roadmap

### ii.1 Startup: what runs when you type `uvicorn app.main:app`

1. Python imports `app/main.py`; the last line `app = create_app()` runs.
2. `config.get_settings()`: `load_dotenv()` has already read `.env` (real env vars win). It checks `JWT_SECRET` (missing or under 16 chars raises `RuntimeError`, so the app does not start). It is `@lru_cache`d, so it is computed once.
3. `data.database.make_engine(url)`: on SQLite it registers a connect hook (`journal_mode=WAL`, `foreign_keys=ON`) with a 30 s busy timeout; on Postgres it uses `pool_pre_ping=True`.
4. `make_session_factory(engine)`: `expire_on_commit=False` (objects stay readable after commit), `autoflush=False`.
5. `FastAPI(..., debug=False)`. **No debug in the run configuration** (handout requirement).
6. `app.state.service = LockInService(lambda: SqlAlchemyUnitOfWork(session_factory))`. This is **dependency injection**: the service receives a *factory* that makes a new unit of work (= new transaction) per use case.
7. `register_error_handlers(app)`, `app.include_router(router)`, `/` redirects to `/app/`, and `frontend/` is mounted at `/app`.

### ii.2 Every request: the common path

```
client ──► FastAPI router ──► dependencies:
              get_service(request)          → app.state.service
              current_user_id(request, creds) → auth.decode_token → user id (str)   [only on protected routes]
              Header("Idempotency-Key")     → required on book/complete (missing → 400)
              body → pydantic schema        → invalid/unknown field → 422
          ──► handler in routes.py  → ONE LockInService method
          ──► service opens `with self._uow_factory() as uow:` (BEGIN)
                 reads via uow.<repo>.get(...), checks rules, writes via conditional UPDATEs
                 uow.commit()   (or an exception → __exit__ → ROLLBACK)
          ──► handler converts domain object → *Out schema (schemas.py) → JSON (camelCase)
   any DomainError ──► errors.domain_error → STATUS_BY_ERROR → problem+json
   AuthError       ──► 401 + WWW-Authenticate: Bearer
   anything else   ──► 500 internal_error (logged, no stack trace to caller)
```

### ii.3 Per-file, per-method reference

#### `app/config.py`
| Name | Does |
|---|---|
| `load_dotenv()` (module level) | Loads `.env` into `os.environ` without overriding existing variables. |
| `DEFAULT_DATABASE_URL` | `sqlite:///./lockin.db`, relative to the folder you run from. |
| `get_database_url()` | `DATABASE_URL` or the SQLite default. Also used by `alembic/env.py`, so app and migrations always hit the same DB. |
| `Settings` | Frozen dataclass: `database_url`, `jwt_secret`, `jwt_expire_minutes`, `seed_password`. |
| `get_settings()` | Validates `JWT_SECRET`, reads the rest with defaults (60 min, `lockin-demo`). Cached. |

#### `app/main.py`
| Name | Does |
|---|---|
| `FRONTEND_DIR` | Absolute path to `frontend/`. |
| `DESCRIPTION` | Markdown shown at the top of `/docs`. |
| `create_app()` | The wiring described in ii.1. Returns the FastAPI app. |
| `root()` | `GET /` returns 307 redirect to `/app/` (hidden from the schema). |
| `app` | Module-level instance that uvicorn and tests import. |

#### `app/interface/auth.py`
| Name | Does |
|---|---|
| `ALGORITHM = "HS256"` | HMAC-SHA256 with one shared secret. |
| `bearer_scheme` | `HTTPBearer(auto_error=False)`: reads `Authorization: Bearer ...`. `auto_error=False` so **we** raise a 401 in our format instead of FastAPI's 403. Also adds the **Authorize** button in Swagger. |
| `AuthError` | Raised for missing/forged/expired tokens; mapped to 401. |
| `create_token(user_id, role, secret, expire_minutes)` | Payload `{sub, role, iat, exp}`; returns `(token, expires_in_seconds)`. |
| `decode_token(token, secret)` | `jwt.decode` with `algorithms=["HS256"]` (pinned, blocks `alg:none` and algorithm confusion) and `require=["exp","sub"]`. Any `PyJWTError` (bad signature, expired, malformed) becomes `AuthError`. Returns `sub` (the user id). |
| `current_user_id(request, credentials)` | FastAPI dependency used by every protected route. No header gives `AuthError("Missing bearer token")`; otherwise it decodes with `request.app.state.settings.jwt_secret`. **Identity comes from the token only.** The `role` claim is not trusted; the service reloads the user from the DB. |

#### `app/interface/errors.py`
| Name | Does |
|---|---|
| `STATUS_BY_ERROR` | The single table domain-error-class → HTTP status (401/403/404/409/400/422). Unknown `DomainError` subclasses fall back to 400. |
| `problem(request, status, code, title, detail, headers, **extra)` | Builds an RFC 9457 body `{type, title, status, code, detail, instance}` with `media_type="application/problem+json"`. `type` is `https://lockin.example/problems/<code-with-dashes>`. |
| `register_error_handlers(app)` | Registers five handlers: |
| ↳ `domain_error` | Any `DomainError` becomes its mapped status, `exc.code`, `exc.title`, `exc.message`. |
| ↳ `auth_error` | `AuthError` becomes 401 `unauthorized` + `WWW-Authenticate: Bearer`. |
| ↳ `validation_error` | Pydantic/FastAPI validation errors. Special case: missing `Idempotency-Key` header gives **400** `idempotency_key_required`; everything else gives **422** `validation_error` with `errors=[{field, message}]`. It **never echoes the input** (it could contain a password). |
| ↳ `http_error` | Starlette errors (unknown route 404 `not_found`, 405 `method_not_allowed`) in problem+json too. |
| ↳ `unexpected` | Catch-all `Exception`: logs the traceback server-side and returns 500 `internal_error` with a generic message. **No stack trace to the caller.** |

#### `app/interface/schemas.py`
| Name | Does |
|---|---|
| `ApiModel` | Base: `alias_generator=to_camel` (Python `start_time` is JSON `startTime`), `populate_by_name=True`, `extra="forbid"` (unknown field gives 422; blocks mass-assignment like `"credits": 999`). |
| `LoginRequest` | `username` 1-64, `password` 1-128 chars. |
| `TokenResponse` | `accessToken`, `tokenType="Bearer"`, `expiresIn`, `userId`, `displayName`, `role`. |
| `SlotCreate` / `SlotUpdate` | Publish (all required) / edit (`location` and/or `startTime`, both optional). |
| `SlotOut` | Slot as JSON, including `version` and `tutorName`. |
| `BookingRequest` | Optional `studentId`, a claim checked against the token. |
| `ReceiptOut` | `appointmentId`, `slotId`, `status`, `course`; returned by book, complete and cancel. |
| `AppointmentOut` | Listing row with slot details and names. |
| `CreditsOut` | `userId`, `displayName`, `role`, `credits`, `hoursEarned`. |
| `ProblemDetails` | Documents the error shape in OpenAPI. |
| `slot_out`, `receipt_out`, `appointment_out`, `credits_out` | Convert domain objects to response models. This keeps the domain free of pydantic. |

#### `app/interface/routes.py`
| Name | Does |
|---|---|
| `problems(**codes)` | Helper to document error responses in OpenAPI: `problems(r409="...")` becomes `{409: {...ProblemDetails...}}`. |
| `get_service(request)` | Dependency returning `app.state.service`. |
| `Service`, `UserId`, `IdemKey` | `Annotated` shortcuts: inject service, authenticated user id, required `Idempotency-Key` header. |
| `login` | `POST /auth/login`: `service.authenticate` then `create_token` then `TokenResponse`. |
| `my_credits` | `GET /users/me/credits`: `service.get_account(user_id)`. |
| `my_appointments` | `GET /users/me/appointments`: `service.list_my_appointments(user_id)` (students: own bookings; tutors: bookings on their slots). |
| `list_slots` | `GET /slots` (public): query filters `courseCode`, `location`, `startsAfter`, `startsBefore`, `tutorId`, `status` mapped to `service.list_slots`. |
| `get_slot` | `GET /slots/{id}` (public): `service.get_slot`. |
| `publish_slot` | `POST /slots` → 201: `service.publish_slot`. |
| `edit_slot` | `PATCH /slots/{id}`: `service.update_slot`. |
| `delete_slot` | `DELETE /slots/{id}` → 204: `service.remove_slot`. |
| `BOOK_RESPONSES` | Documents the 201 + `Idempotent-Replayed` header and errors. |
| `book_slot` | `POST /slots/{id}/appointments` → 201: `service.book_slot(user_id, slot_id, key, claimed_student_id=body.student_id)`. If `receipt.replayed`, it sets `Idempotent-Replayed: true`. |
| `complete_appointment` | `POST /appointments/{id}/complete`: `service.complete_appointment`; same replay header. |
| `cancel_appointment` | `DELETE /appointments/{id}`: `service.cancel_appointment`. |

**Notice:** no handler contains an `if` about business state. That is the "thin handler" proof.

#### `app/domain/models.py`
| Name | Does |
|---|---|
| `SLOT_MINUTES=15`, `BOOKING_COST_CREDITS=1`, `CANCELLATION_WINDOW=24h` | The single home of the business numbers. |
| `utcnow()` | Timezone-aware UTC now. |
| `new_id(prefix)` | `s_3fa91c02be`: 10 random hex chars from uuid4. Not guessable, but **security does not rely on it**. |
| `ensure_utc(dt)` | Naive gets UTC; aware gets converted to UTC. (SQLite returns naive datetimes, so this keeps comparisons safe.) |
| `Role`, `SlotStatus` (`open/booked/removed`), `AppointmentStatus` (`confirmed/cancelled/completed`) | String enums. |
| `User` | `password_hash` has `repr=False` so it never shows in logs. |
| `TutorSlot.assert_owned_by(user_id)` | Tutor ownership, else `ForbiddenAccess`. |
| `TutorSlot.assert_bookable(now)` | Not open gives `SlotAlreadyBooked`; started gives `SlotInPast`. |
| `TutorSlot.inside_cancellation_window(now)` | `start - now < 24h` means too late. |
| `Appointment.assert_owned_by(user_id)` | **The IDOR defence**: `student_id != caller` gives `ForbiddenAccess`. |
| `Appointment.assert_confirmed()` | Not confirmed gives `InvalidAppointmentState`. |
| `AppointmentView` | Appointment + slot + student name (for listings). |
| `AppointmentReceipt` | Result of book/cancel/complete. `to_json()` (drops `replayed`) is stored in the idempotency table; `from_json(raw, replayed=True)` rebuilds the original answer. |
| `IdempotencyRecord` | `(user_id, key) → operation, status_code, response_json, created_at`. |

#### `app/domain/exceptions.py`
`DomainError(message)` is the base, with class attributes `code` and `title`; `message` defaults to `title`. Subclasses and their HTTP status (mapped in `errors.py`):
`InvalidCredentials` 401 · `ForbiddenAccess` 403 · `SlotNotFound` 404 · `AppointmentNotFound` 404 · `SlotAlreadyBooked` 409 · `SlotInPast` 409 · `TooLateToCancel` 409 · `InsufficientCredits` 409 · `InvalidAppointmentState` 409 · `IdempotencyKeyRequired` 400 · `IdempotencyKeyReused` 422 · `ValidationFailure` 422.

#### `app/domain/ports.py`
`typing.Protocol` classes (structural interfaces: "anything with these methods"):
- `UserRepository`: `get`, `get_by_username`, `debit_credits(user_id, amount) -> bool`, `credit(user_id, credits, hours)`
- `SlotRepository`: `get`, `list(...)`, `add`, `reserve(id, expected_version) -> bool`, `release(id) -> bool`, `update_if_open(id, v, changes) -> bool`, `remove_if_open(id, v) -> bool`
- `AppointmentRepository`: `add`, `get`, `set_status_if(id, expected, new) -> bool`, `list_for_student`, `list_for_tutor`
- `IdempotencyRepository`: `get(user_id, key)`, `add(record)`
- `UnitOfWork`: has the four repos, `__enter__`, `__exit__`, `commit()`

The `-> bool` returns are the key design: **every contended write reports whether it actually happened** (rows affected == 1).

#### `app/domain/security.py`
| Name | Does |
|---|---|
| `_ITERATIONS = 120_000` | PBKDF2 work factor. |
| `hash_password(pw)` | Random 16-byte salt, PBKDF2-HMAC-SHA256, stored as `pbkdf2_sha256$120000$<salt hex>$<hash hex>`. |
| `verify_password(pw, stored)` | Parses the stored string (malformed gives `False`), recomputes, compares with `hmac.compare_digest` (constant time). |

#### `app/domain/services.py` (`LockInService`)
| Method | Steps |
|---|---|
| `__init__(uow_factory)` | Stores the factory. Tests and `main.py` inject the SQL one. |
| `authenticate(username, password)` | Load by username (stripped). Unknown user **or** wrong password gives the same `InvalidCredentials` (no user enumeration). |
| `get_account(user_id)` | Load user; deleted user gives 403. |
| `list_slots(...)` | Validate `status ∈ {open, booked, all}`; normalise datetimes to UTC; for `open`, force `startsAfter >= now` (never advertise started slots); upper-case course code; call `uow.slots.list`. |
| `get_slot(id)` | Missing **or removed** gives `SlotNotFound`. |
| `publish_slot(tutor_id, course, loc, start)` | Caller must be a tutor (role from **DB**); `_valid_course_code` (regex `^[A-Z]{2,5} \d{3}[A-Z]?$`), `_valid_location`; start must be future; `new_id("s")`; add; commit. |
| `update_slot(tutor_id, slot_id, location, start)` | Needs at least one field; load; `slot.assert_owned_by` (403); must be open (409); validate; **`update_if_open(id, version, changes)`** returns False if booked/changed since read, giving 409; commit; re-read. |
| `remove_slot(tutor_id, slot_id)` | Same guards; **`remove_if_open`** (soft delete to `removed`). |
| `book_slot(student_id, slot_id, key, claimed_student_id)` | `_valid_key`; body `studentId` must equal token user (403); `operation="book:<slot>"`; call `_book`. **Safety net:** if `_book` raises `SlotAlreadyBooked`, check `_find_replay`. If a *same-key* twin won the race, return the winner's receipt instead of 409. |
| `_book(...)` | **One transaction:** load student (must be `student`); `_replay_from` (replay or 422); load slot (404); `assert_bookable` (409); credits check (409); **`reserve(slot.id, slot.version)`** (0 rows gives `SlotAlreadyBooked`, so rollback); **`debit_credits`** (atomic `credits >= 1`); add `Appointment`; add `IdempotencyRecord` with the receipt JSON; **commit**. Booking + debit + key record succeed or fail together. |
| `cancel_appointment(user_id, appt_id)` | Load (404); **`assert_owned_by` (403, IDOR)**; `assert_confirmed` (409); load slot; **24h rule** (409 `too_late_to_cancel`); `set_status_if(confirmed→cancelled)` (guards a double cancel race); `slots.release` (`open`, version+1); refund credit; commit. |
| `complete_appointment(tutor_id, appt_id, key)` | `_valid_key`; tutor role; `_replay_from`; load appointment + slot; **`slot.assert_owned_by(tutor_id)`** (only that session's tutor); `assert_confirmed`; `set_status_if(confirmed→completed)`; `users.credit(tutor, 1, 0.25h)`; store idempotency record (status 200); commit. |
| `list_my_appointments(user_id)` | Tutor: appointments on their slots; student: their own. Never takes a user id from the request. |
| `_valid_key(key)` | Empty gives 400; over 128 chars gives 422. |
| `_valid_course_code`, `_valid_location` | Validation helpers (422). |
| `_replay_from(uow, user, key, op)` | No record gives `None`; record for a **different** op gives `IdempotencyKeyReused`; same op gives the stored receipt with `replayed=True`. |
| `_find_replay(...)` | `_replay_from` in a fresh transaction (used by the safety net). |

#### `app/data/database.py`
`make_engine(url)` and `make_session_factory(engine)`; see ii.1. WAL lets SQLite readers proceed while one writer writes; SQLite still allows **one writer at a time**.

#### `app/data/orm.py`
`Base` plus `UserRow`, `SlotRow`, `AppointmentRow`, `IdempotencyRow` (composite PK `user_id + idempotency_key`). Must match the migrations (migrations are the source of truth for the real schema; `orm.py` is how Python reads/writes it).

#### `app/data/repositories.py`
| Name | Does |
|---|---|
| `_user`, `_slot`, `_appointment` | **Data Mapper**: ORM row to plain domain dataclass (and `ensure_utc` on datetimes). The domain never sees an ORM object. |
| `SqlUserRepository.get / get_by_username` | Simple selects. |
| `.debit_credits(user, amount)` | `UPDATE users SET credits=credits-:a WHERE id=:u AND credits>=:a`; returns `rowcount==1`. Atomic; cannot go negative. |
| `.credit(user, credits, hours)` | `UPDATE users SET credits=credits+:c, hours_earned=hours_earned+:h`. Relative update, so there are no lost updates. |
| `SqlSlotRepository.get` | Slot joined with the tutor's display name. |
| `.list(...)` | Builds the filtered query; `location` is `ILIKE %x%` (parameterised, no injection); ordered by start; `LIMIT 200`. |
| `.add(slot)` | Insert. |
| **`.reserve(id, expected_version)`** | `UPDATE tutor_slots SET status='booked', version=version+1 WHERE id=? AND version=? AND status='open'`. **The contended-resource guard.** |
| `.release(id)` | `booked → open`, version+1. |
| `.update_if_open(id, v, changes)` | Edit guarded by version + open. |
| `.remove_if_open(id, v)` | Soft delete guarded by version + open. |
| `SqlAppointmentRepository.add / get` | Insert / by PK. |
| `.set_status_if(id, expected, new)` | Conditional state transition (`WHERE status=:expected`). |
| `._views(condition)` | Appointment JOIN slot JOIN tutor JOIN student (two `aliased(UserRow)`), ordered, `LIMIT 200`. |
| `.list_for_student / list_for_tutor` | `_views` with a different WHERE. |
| `SqlIdempotencyRepository.get / add` | By composite PK / insert. |
| `SqlAlchemyUnitOfWork` | `__enter__` opens a Session and creates the four repos on **the same session** (same transaction). `commit()` commits and marks committed. `__exit__` rolls back if an exception happened **or** `commit()` was never called, then closes. "Forgot to commit" therefore means "nothing changed", the safe default. |

`execution_options(synchronize_session=False)` tells SQLAlchemy not to try to update in-memory objects after a bulk UPDATE. We don't hold any, and we re-read after commit when needed.

#### `app/data/seed.py`
`main()`: if any user exists, prints "already seeded" and stops. Otherwise it creates `student_a..j` (10 credits each), `tutor_1` (Tara), `tutor_2` (Theo), and slots dated **relative to now**:

| Slot | Tutor | When | Status |
|---|---|---|---|
| `s_demo_math1` | tutor_1 | +3 days | open |
| `s_demo_math2` | tutor_1 | +3 days 15 min | open |
| `s_demo_comp1` | tutor_1 | +4 days | open |
| `s_demo_phys1` | tutor_2 | +5 days | open |
| `s_demo_chem1` | tutor_2 | +6 days | open |
| `s_demo_booked` | tutor_1 | +7 days | booked v2 (appointment `a_demo_1`, student_a) |
| `s_demo_soon` | tutor_2 | **+3 hours** | booked v2 (appointment `a_demo_soon`, student_a) |

`student_a` ends with 8 credits. **Reseed on demo day** so `a_demo_soon` is still within 24h.

#### `alembic/`
- `env.py`: sets `sqlalchemy.url` from `get_database_url()` (`%` escaped for configparser); `target_metadata=None` because migrations are hand-written; supports offline (`--sql`) and online mode.
- `001`: `upgrade()` creates the tables, `CHECK role IN (...)`, `CHECK credits >= 0`, `CHECK status IN (...)`, index `(course_code, start_time)`, index on `appointments.student_id`, **partial unique index** `uq_live_appointment_per_slot ON appointments(slot_id) WHERE status <> 'cancelled'`, and the idempotency table. `downgrade()` drops everything in reverse.
- `002`: `upgrade()` adds `version INTEGER NOT NULL DEFAULT 1` (the default fills existing rows). `downgrade()` uses `batch_alter_table` because SQLite can't `DROP COLUMN` directly (Alembic copies the table).
- Chain: `001 (down_revision=None) → 002 (down_revision="001")`. The current revision is stored in table `alembic_version`.

#### `test_concurrency.py` (root)
`login`, `auth`, `credits` helpers; `main()`: tutor_1 publishes a fresh slot at +3 days; logs in N students (cycling a..j); records balances; `threading.Barrier(N)` makes every thread fire at once with its **own** random key; tallies status codes; reads the slot; sums credits charged. PASS iff `1×201`, `(N-1)×409`, `booked`, `version==2`, `charged==1`. Exit code 0/1.

#### `scripts/export_openapi.py`
Imports `app.main.app` (with a dummy `JWT_SECRET` if none), dumps `app.openapi()` to YAML. `--check` compares with the file and exits non-zero if different.

### ii.4 Flow walkthroughs

**A. Login (`POST /auth/login`)**
`schemas.LoginRequest` (422 if bad) → `routes.login` → `LockInService.authenticate` → `uow.users.get_by_username` → `security.verify_password` → (fail: `InvalidCredentials` → 401) → `auth.create_token` → `TokenResponse`.

**B. Book (`POST /slots/{id}/appointments`)**: the key flow
1. FastAPI: `IdemKey` header (missing → 400), `current_user_id` (bad token → 401), optional `BookingRequest` (unknown field → 422).
2. `routes.book_slot` → `service.book_slot` → `_valid_key`, `studentId` claim check (403).
3. `_book` in one UoW: role check → `_replay_from` → slot exists → `assert_bookable` → credit check → **`reserve`** → **`debit_credits`** → add appointment → add idempotency record → **commit**.
4. Loser of a race: `reserve` returns False → `SlotAlreadyBooked` → `__exit__` rolls back → `book_slot` checks `_find_replay` (none for a different key) → re-raise → `errors.domain_error` → 409 `slot_already_booked`.
5. `receipt_out` → 201 (+ `Idempotent-Replayed: true` on replay).

**C. Cancel (`DELETE /appointments/{id}`)**
`current_user_id` → `service.cancel_appointment`: get (404) → **`Appointment.assert_owned_by` (403)** → `assert_confirmed` (409) → slot → **`inside_cancellation_window` (409)** → `set_status_if` → `release` (slot open, version+1) → `credit` refund → commit → receipt.

**D. Complete (`POST /appointments/{id}/complete`)**
Key + tutor role → replay check → load appointment/slot → **`TutorSlot.assert_owned_by`** (403 for other tutors and students) → `assert_confirmed` → `set_status_if(completed)` → tutor `credit(+1, +0.25h)` → store idempotency record → commit.

**E. Publish / edit / delete slot**
Publish: role from DB → validation → insert. Edit/delete: `assert_owned_by` (403) → open? (409) → `update_if_open` / `remove_if_open` with the **version read earlier** (0 rows → 409, i.e. a student booked it or another tab edited it in between).

**F. Listings**
`/slots` is public and filtered in SQL; `/users/me/*` use only the token's id. There is no `{userId}` in any URL, so there is nothing to tamper with.

### ii.5 Concept → where it lives

| Concept (chapter) | Where |
|---|---|
| Published contract (Ch 2-3) | `openapi.yaml`, generated from `routes.py` + `schemas.py`; live at `/docs`, `/openapi.json` |
| Error model (Ch 3) | `interface/errors.py` (`problem`, `STATUS_BY_ERROR`); codes in `domain/exceptions.py` |
| Idempotency (Ch 3) | `services._replay_from`, `_book`, `complete_appointment`; table `idempotency_records`; header handling in `routes.py` |
| Layering (Ch 5-6) | folders + `domain/ports.py` + `main.py` + `tests/test_layering.py` |
| Service Layer / Domain Model (Fowler) | `LockInService` / entity methods in `models.py` |
| Repository + Data Mapper | `data/repositories.py` (`_user`, `_slot`, `_appointment`) |
| Unit of Work | `SqlAlchemyUnitOfWork`; one `with` per use case |
| Optimistic Offline Lock (Ch 7) | `tutor_slots.version` (migration 002) + `reserve`/`update_if_open`/`remove_if_open` |
| DB safety nets | migration 001: `CHECK credits >= 0`, partial unique index |
| Authentication (Ch 8) | `interface/auth.py` |
| Authorization (Ch 8) | `assert_owned_by` (both entities) + role checks, called **in** `services.py` |
| IDOR defence | `Appointment.assert_owned_by` in `cancel_appointment` |
| Password storage | `domain/security.py` |
| Input validation | `schemas.py` (`extra="forbid"`, lengths) + `services._valid_*` |
| No stack traces | `errors.unexpected` |
| Persistence + migrations (Ch 6-7) | `alembic/versions/001`, `002`; `alembic/env.py` |
| Config / no secrets (Ch 10) | `config.py`, `.env.example`, `.gitignore`, `.dockerignore`, compose `${JWT_SECRET:?}` |
| Container (Ch 10) | `Dockerfile`, `docker-compose.yml` |
| 24h rule | `CANCELLATION_WINDOW` + `TutorSlot.inside_cancellation_window` |
| Race reproduction | `test_concurrency.py`, `tests/test_concurrency.py` |
| **Not built yet** | outbox + foreign service (Ch 9), health checks + correlation-id logs (Ch 10-11), rate limit (Ch 12), `blockCount` contract change, conformance test. See `REMAINING_WORK.md`. |

### ii.6 Version lifecycle (draw this on the board)

```
open v1 ──book──► booked v2 ──cancel──► open v3 ──book──► booked v4
   │
   ├─edit──► open v2      (tutor's other tab still holds v1 → its edit hits 0 rows → 409)
   └─delete─► removed v2
```

### ii.7 The race, step by step (Postgres, default READ COMMITTED)

| Time | Student 1 (T1) | Student 2 (T2) |
|---|---|---|
| t1 | `SELECT` slot: open, v1 | `SELECT` slot: open, v1 |
| t2 | `UPDATE ... WHERE version=1 AND status='open'` gets the row lock, 1 row | same UPDATE **waits** for T1's row lock |
| t3 | debit, insert appointment + key, `COMMIT` | lock released; Postgres **re-checks the WHERE on the new row** (v2, booked): no match, 0 rows |
| t4 | 201 | `SlotAlreadyBooked` → ROLLBACK → 409 |

SQLite: only one writer at a time (the DB file lock), so T2's UPDATE runs after T1 commits and sees v2: 0 rows. Same outcome.

---

## iii) Questions you may be asked

### Contract & interface
1. **Where's your contract; how do you keep it in sync?** `openapi.yaml`, generated from the code (`python scripts/export_openapi.py`); `--check` fails if stale. Code-first, so it can't drift silently.
2. **Why REST?** Resources map naturally (slots, appointments), status codes express our errors, headers carry `Idempotency-Key`, and OpenAPI is the required contract format. GraphQL/gRPC would only replace `app/interface/`.
3. **Why `POST /slots/{id}/appointments` and not `POST /appointments`?** An appointment is created *on* a slot; the URL names the contended resource.
4. **Why does cancel use DELETE but return a body?** It returns the receipt (status `cancelled`) so the client sees the result. The row isn't physically deleted; its state changes (history kept).
5. **Why 409 vs 400 vs 422?** 400 = malformed request (missing required header); 422 = well-formed but invalid data (bad course code, reused key); 409 = valid request that conflicts with the resource's current state (booked, too late, no credits).
6. **What's RFC 9457?** Standard `application/problem+json` (`type, title, status, detail, instance`). We add a stable machine-readable `code`; clients switch on `code`, not on text.
7. **What's a backward-compatible change?** Adding an optional field or a new endpoint; old clients keep working. Removing/renaming fields or making something required is breaking. Planned: optional `blockCount` (default 1).
8. **Why camelCase?** JSON convention; `alias_generator=to_camel` keeps Python snake_case internally.

### Layering & domain design
9. **Show me there's no business logic in a handler.** `routes.py`: each handler is "call one service method, convert". All rules (`if` on state) are in `services.py`/`models.py`.
10. **What's in `ports.py` and why?** Abstract interfaces (Protocols). The domain depends on them; the data layer implements them. That is dependency inversion: Interface → Domain ← Data.
11. **How is the rule enforced?** `tests/test_layering.py` scans imports.
12. **Why a Unit of Work?** One transaction per use case: reserve + debit + appointment + idempotency record all commit or none do.
13. **Domain Model or Transaction Script?** Domain Model + Service Layer: entities own small invariants (`assert_owned_by`, `assert_bookable`), the service orchestrates. Honest: entities are light.
14. **Why convert rows to dataclasses?** So the domain never depends on SQLAlchemy, and could be tested with fake repos.
15. **What's `main.py` for?** The composition root: the one place that knows the concrete classes and wires them.

### Concurrency (20% of the grade)
16. **What's the contended resource?** A `tutor_slots` row (one slot, one student). Secondary: the student's credit balance.
17. **Explain the race.** Two requests read "open v1"; without a guard both write "booked" → double booking + double charge (a lost update).
18. **How do you prevent it?** Conditional UPDATE with `version` and `status='open'`; check rows affected; 0 means lost, so rollback and 409. (ii.7.)
19. **Why optimistic and not `SELECT ... FOR UPDATE`?** Contention is bursty and short; reads (browsing slots) should never block; no held locks or deadlock risk; the loser gets an immediate clean 409. Pessimistic is simpler to reason about but holds locks during the transaction and makes others wait. Both are valid; I chose optimistic per the proposal.
20. **If status already guards it, why `version`?** `status` alone only stops double *booking*. `version` detects *any* change since you read: e.g. a tutor editing the same open slot in two tabs (lost update), or cancel-then-rebook. It generalises the guard.
21. **What if the DB guard failed anyway?** Last line of defence: the partial unique index (one non-cancelled appointment per slot) and `CHECK credits >= 0`.
22. **Can credits go negative under concurrency?** No: `UPDATE ... WHERE credits >= 1` is atomic; plus the CHECK constraint.
23. **Isolation level?** Default (Postgres READ COMMITTED). The conditional UPDATE is correct there because Postgres re-evaluates the WHERE after waiting on the row lock. (Live change below.)
24. **What about the same student double-clicking?** Same `Idempotency-Key`: the second gets the stored response. Racing twins with the same key: the loser's `SlotAlreadyBooked` triggers `_find_replay`, which returns the winner's receipt (tested by `test_same_key_retry_storm_yields_one_booking`).
25. **How do you prove it?** `python test_concurrency.py` (HTTP, real server) and `tests/test_concurrency.py` (threads + barrier).
26. **SQLite vs Postgres?** Same SQL. SQLite serialises writers; Postgres is truly concurrent with row locks. Both pass.

### Security (15%)
27. **Authentication vs authorization?** Authn = who are you (JWT in `auth.py`, 401). Authz = may you do this to that object (service, 403).
28. **Which attack did you defend?** IDOR: `student_b` sends `DELETE /appointments/a_demo_1` (student_a's). `cancel_appointment` loads it and calls `assert_owned_by(token user)` → 403, nothing changes.
29. **Why is the check in the service, not the route?** It needs the loaded object, and every client (REST, future GraphQL, a script) passes through the service. The handout demands "enforced in the service layer".
30. **Forged token?** Signature check with the server secret → 401. `alg:none` blocked by pinning `algorithms=["HS256"]`. Tests cover both.
31. **What's in the JWT? Is it encrypted?** `sub`, `role`, `iat`, `exp`. Signed, **not encrypted**: anyone can base64-decode it, so never put secrets in it.
32. **Do you trust the `role` claim?** No. The service reloads the user from the DB and checks the role there.
33. **Why HS256, not RS256?** One service both issues and verifies. RS256 (public/private key) is for when other services must verify but must not mint tokens.
34. **Token expiry / revocation?** `exp` required, 60 min default. No refresh tokens, no revocation list (stateless JWT); rotating `JWT_SECRET` invalidates all tokens. Known limitation.
35. **Passwords?** Salted PBKDF2-SHA256, 120k iterations, constant-time compare. Same error for unknown user and wrong password (no enumeration). Small timing difference remains (we skip hashing for unknown users); known limitation.
36. **Why 403 and not 404 for someone else's appointment?** The proposal specifies 403. Trade-off: 404 would hide existence. (Live change below.)
37. **Why accept `studentId` in the body at all?** The proposal contract shows it; we treat it as a claim that must match the token, else 403. Never trust the body over the token (confused-deputy defence).
38. **Malicious input?** Pydantic types + lengths, `extra="forbid"` (no mass assignment), course-code regex, parameterised SQL (no injection), catch-all 500 without stack trace, validation errors never echo input.
39. **Secrets?** Env vars only; app refuses to start without `JWT_SECRET`; `.env` git- and docker-ignored; compose fails if `JWT_SECRET` unset.
40. **Known security gaps?** No HTTPS locally (a TLS proxy would do it), no login rate limiting, no refresh/revocation, token in `sessionStorage` in the test UI.

### Persistence & ops
41. **What do your migrations do?** 001: schema + constraints; 002: `version` column. Ordered by `down_revision`; `alembic upgrade head` runs what's missing; `alembic_version` stores the current one.
42. **Why `server_default="1"` in 002?** Existing rows need a value for a NOT NULL column.
43. **Why `batch_alter_table` in downgrade?** SQLite can't drop a column directly; batch mode rebuilds the table.
44. **Would you ever edit 001?** No, once it has run anywhere. Add 003.
45. **Does data survive restart?** Yes: it's in the DB (file or Postgres; compose uses the named volume `lockin_pgdata`).
46. **Why soft delete slots?** Appointments reference slots by FK; history must stay valid.
47. **What's not done yet?** Outbox + foreign notification service, health checks, correlation-id logs, rate limiting, `blockCount`, conformance test. Be upfront.

### Coding questions (they point at a line and ask "what does this do?")
48. `res.rowcount == 1` in `reserve`: the number of rows the UPDATE changed; 1 = we won, 0 = someone changed it first.
49. `version=SlotRow.version + 1`: computed **in SQL**, not Python, so it's atomic.
50. `with self._uow_factory() as uow:`: opens a transaction; leaving without `commit()` or with an exception rolls back.
51. `Depends(current_user_id)`: FastAPI runs it before the handler; its return value is the user id; it raises → 401.
52. `HTTPBearer(auto_error=False)`: so a missing header gives *our* 401 problem+json instead of FastAPI's default.
53. `Annotated[str, Header(alias="Idempotency-Key")]` without a default: the header is required → missing → validation error → mapped to 400.
54. `@lru_cache` on `get_settings`: read env once.
55. `expire_on_commit=False`: objects stay usable after commit (we return them).
56. `ensure_utc`: SQLite returns naive datetimes; comparing naive with aware raises `TypeError`.
57. `hmac.compare_digest`: constant-time compare against timing attacks.
58. `extra="forbid"`: unknown JSON keys → 422.
59. `AppointmentReceipt.to_json` drops `replayed`: the stored response is the original answer; `replayed` is set when reading it back.
60. `Protocol`: structural typing; `SqlSlotRepository` doesn't inherit from it, it just has the methods.

### Live changes to rehearse (do each once, run `pytest -q`, then `git checkout .` to undo)

**1. Cancellation window 12h** in `app/domain/models.py`:
```python
CANCELLATION_WINDOW = timedelta(hours=12)
```
Tests still pass (`a_demo_soon` is 3h away). Mention the docstring/README say 24h.

**2. Booking costs 2 credits**: `BOOKING_COST_CREDITS = 2`. It is used for the debit, the refund and the tutor payout. `test_book_happy_path_and_credits` (expects −1) and `test_concurrency.py` (expects 1 charged) will fail; that's expected, so update them.

**3. Add a field to a response (one the receipt already has)**: add `studentId` to `ReceiptOut`:
```python
# schemas.py
class ReceiptOut(ApiModel):
    appointment_id: str
    slot_id: str
    student_id: str          # new
    status: str
    course: str

def receipt_out(r):
    return ReceiptOut(appointment_id=r.appointment_id, slot_id=r.slot_id,
                      student_id=r.student_id, status=r.status, course=r.course_code)
```
Then `python scripts/export_openapi.py`. This is additive, so it is backward compatible.

**3b. Add a field the receipt doesn't have yet** (e.g. `startTime`): add `start_time: str | None = None` to `AppointmentReceipt` (**default needed**: old idempotency records stored without it must still load in `from_json`), set `start_time=slot.start_time.isoformat()` in `_book`, `cancel_appointment`, `complete_appointment`, then expose it in `ReceiptOut`/`receipt_out`. Good talking point: stored replay data is also a contract.

**4. Return 404 instead of 403 for someone else's appointment** in `models.py`:
```python
from .exceptions import AppointmentNotFound, ForbiddenAccess, ...
def assert_owned_by(self, user_id):
    if self.student_id != user_id:
        raise AppointmentNotFound()
```
Update `test_idor_...` to expect 404 / `appointment_not_found`.

**5. Tighten an authorization/business check**, e.g. a tutor may only complete a session after it started. In `complete_appointment`, after `slot.assert_owned_by(tutor_id)`:
```python
if utcnow() < slot.start_time:
    raise InvalidAppointmentState("Session has not started yet")
```
(`utcnow` is already imported.) `test_complete_transfers_credit_and_hours_once` uses a future slot, so it now gets 409; adjust the test (pass a `now` parameter or create the slot then fake time).

Another tightening: students can only see open slots, not `status=booked`/`all` (`list_slots` is public). Raise `ValidationFailure` unless `status == "open"`, or require a tutor token for other statuses.

**6. Change the isolation level** in `app/data/database.py`:
```python
return create_engine(url, pool_pre_ping=True, isolation_level="REPEATABLE READ")  # or "SERIALIZABLE"
```
What happens: in Postgres REPEATABLE READ, the losing concurrent UPDATE does **not** return 0 rows; it raises *"could not serialize access due to concurrent update"*. Today that becomes a 500 `internal_error`. Fix: in `reserve`, catch `sqlalchemy.exc.OperationalError` and return `False` (or map it to 409 / retry). Great answer: "READ COMMITTED is sufficient because the conditional UPDATE re-checks the row; stricter levels turn conflicts into errors I'd need to catch."

**7. Make a handler idempotent**: `cancel_appointment` takes no key today (a retry gives 409 "already cancelled"). Add `idempotency_key: IdemKey` to the route, pass it in, and in the service copy the pattern from `complete_appointment`: `key = self._valid_key(...)`, `operation = f"cancel:{appointment_id}"`, `_replay_from` at the top, `uow.idempotency.add(IdempotencyRecord(..., status_code=200, ...))` before `commit()`. Regenerate `openapi.yaml`. Note: making the header **required** is a breaking change; make it optional (`Header(default=None)`) to stay backward compatible.

**8. Switch to pessimistic locking** (if asked to compare) in `reserve`:
```python
row = self.s.execute(select(SlotRow).where(SlotRow.id == slot_id).with_for_update()).scalar_one_or_none()
if row is None or row.status != "open":
    return False
row.status, row.version = "booked", row.version + 1
return True
```
`FOR UPDATE` is ignored on SQLite (it serialises writers anyway).

**9. Show the bug the guard prevents**: remove both `SlotRow.version == expected_version` and `SlotRow.status == ...` from `reserve`'s WHERE, restart, run `python test_concurrency.py`: every request now "reserves" the slot, so the losers fail later when inserting a second live appointment. The partial unique index (the last line of defence) rejects it and they get **500 `internal_error`** instead of a clean 409, and the script reports FAIL. That shows why the guard belongs in the UPDATE: correct status codes, no wasted work. **Restore immediately.**

---

## iv) Testing step by step

You're on macOS with PostgreSQL 18 (EDB installer, `/Library/PostgreSQL/18/bin/psql` on PATH) and Docker installed. Each option below starts from a clean state.

### Option A: SQLite (fastest, zero setup)
```bash
cd lockin-service
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # then set JWT_SECRET, e.g. python -c "import secrets;print(secrets.token_urlsafe(32))"
alembic upgrade head          # creates lockin.db with migrations 001, 002
python -m app.data.seed
uvicorn app.main:app --port 8000
```
Open http://localhost:8000/ (test console) and http://localhost:8000/docs (Swagger).

### Option B: PostgreSQL installed locally
1. Make sure the server is running: `pg_isready -h localhost` should say "accepting connections" (EDB installs it as a service; otherwise start it from pgAdmin or `sudo -u postgres /Library/PostgreSQL/18/bin/pg_ctl -D /Library/PostgreSQL/18/data start`).
2. Create the role and databases (once), as the superuser you set during installation:
   ```bash
   psql -h localhost -U postgres
   ```
   ```sql
   CREATE USER lockin WITH PASSWORD 'lockin';
   CREATE DATABASE lockin OWNER lockin;
   CREATE DATABASE lockin_test OWNER lockin;   -- for pytest on Postgres
   \q
   ```
3. In `.env`, **comment out** the SQLite line and enable:
   ```
   DATABASE_URL=postgresql+psycopg2://lockin:lockin@localhost:5432/lockin
   ```
   (URL-encode special characters in passwords: `@` → `%40`.) Make sure no shell variable overrides it: `unset DATABASE_URL`.
4. Confirm which DB the app will use:
   ```bash
   python -c "from app.config import get_database_url; print(get_database_url())"
   ```
5. `alembic upgrade head` → `python -m app.data.seed` → `uvicorn app.main:app --port 8000`.
6. Inspect:
   ```bash
   psql -h localhost -U lockin -d lockin
   ```
   ```sql
   \dt                                           -- 5 tables incl. alembic_version
   SELECT * FROM alembic_version;                -- 002
   SELECT username, role, credits, hours_earned FROM users ORDER BY username;
   SELECT id, status, version, start_time FROM tutor_slots ORDER BY start_time;
   SELECT id, slot_id, student_id, status FROM appointments;
   SELECT user_id, idempotency_key, operation, status_code FROM idempotency_records;
   ```
   In pgAdmin: Servers > PostgreSQL 18 > Databases > lockin > Schemas > public > Tables (right-click > Refresh).
7. pytest on Postgres (needs an **empty** DB each time):
   ```bash
   psql -h localhost -U postgres -c "DROP DATABASE IF EXISTS lockin_test WITH (FORCE);" -c "CREATE DATABASE lockin_test OWNER lockin;"
   TEST_DATABASE_URL=postgresql+psycopg2://lockin:lockin@localhost:5432/lockin_test pytest -q
   ```

### Option C: Docker Compose (API + its own Postgres)
```bash
open -a Docker                 # start Docker Desktop; wait until `docker info` works
cp .env.example .env           # JWT_SECRET must be set; the DATABASE_URL line is ignored by compose
docker compose up --build      # db healthy → api: alembic upgrade head → seed → uvicorn on :8000
```
- Stop any local `uvicorn` on 8000 first.
- Inside Docker the API reaches Postgres at host `db`; that Postgres is **not** published to your Mac, so it does not clash with your local 5432 and pgAdmin cannot see it. Inspect it with:
  `docker compose exec db psql -U lockin -d lockin -c "SELECT id,status,version FROM tutor_slots;"`
- `docker compose logs -f api` for logs; `docker compose down` (keep data); `docker compose down -v` (wipe the volume).
- **Not yet verified end to end. Run it once before the demo.**

### Automated checks (any option)
```bash
pytest -q                                   # 25 passed (temp SQLite built from the real migrations)
python scripts/export_openapi.py --check    # "openapi.yaml is up to date"
python test_concurrency.py                  # server must be running; RESULT: PASS
N_REQUESTS=30 python test_concurrency.py    # heavier race
bash scripts/demo_curl.sh                   # all 16 scenarios with expected status in each heading
```
The race script charges one credit per run, so reseed between rehearsals.

### Manual curl scenarios (copy-paste)
```bash
B=http://localhost:8000
login(){ curl -s -X POST $B/auth/login -H 'Content-Type: application/json' \
  -d "{\"username\":\"$1\",\"password\":\"lockin-demo\"}" | python3 -c 'import sys,json;print(json.load(sys.stdin)["accessToken"])'; }
A=$(login student_a); SB=$(login student_b); T1=$(login tutor_1); T2=$(login tutor_2)

curl -s "$B/slots?courseCode=MATH%20204"                                                   # 200, public
curl -i -X POST $B/slots/s_demo_math1/appointments -H "Authorization: Bearer $SB" -H "Idempotency-Key: k1"   # 201
curl -i -X POST $B/slots/s_demo_math1/appointments -H "Authorization: Bearer $SB" -H "Idempotency-Key: k1"   # 201 + Idempotent-Replayed: true
curl -s -X POST $B/slots/s_demo_math2/appointments -H "Authorization: Bearer $SB" -H "Idempotency-Key: k1"   # 422 idempotency_key_reused
curl -s -X POST $B/slots/s_demo_math2/appointments -H "Authorization: Bearer $SB"                            # 400 idempotency_key_required
curl -s -X POST $B/slots/s_demo_math1/appointments -H "Authorization: Bearer $A"  -H "Idempotency-Key: z1"   # 409 slot_already_booked
curl -s -X DELETE $B/appointments/a_demo_1    -H "Authorization: Bearer $SB"                                 # 403 forbidden (IDOR)
curl -s -X DELETE $B/appointments/a_demo_soon -H "Authorization: Bearer $A"                                  # 409 too_late_to_cancel
curl -s -o /dev/null -w '%{http_code}\n' $B/users/me/credits                                                 # 401
curl -s -o /dev/null -w '%{http_code}\n' $B/users/me/credits -H "Authorization: Bearer x.y.z"                # 401
curl -s -X PATCH $B/slots/s_demo_math2 -H "Authorization: Bearer $T2" -H 'Content-Type: application/json' -d '{"location":"x"}'  # 403
curl -s $B/users/me/credits -H "Authorization: Bearer $SB"                                                   # credits 9
```
Inspect a token: `echo $SB | cut -d. -f2 | base64 -d 2>/dev/null` shows `sub`, `role`, `exp` (readable, because it's signed, not encrypted).

### Swagger UI (good for the live demo)
`/docs` → `POST /auth/login` → *Try it out* → copy `accessToken` → **Authorize** (top right) → paste → call endpoints. For booking, type the `Idempotency-Key` field yourself (e.g. `k1`) and press Execute twice.

### Test console (`/app/`)
Log in as `student_b` → Book a slot → balance drops → Cancel (if >24h) → refund. Log in as `tutor_1` → publish a slot → see bookings → Complete. Errors show the API's `detail`.

### Persistence check
Book something → stop uvicorn (Ctrl+C) → start it again → log in → the booking and balance are still there.

### Reset to a clean state (do this before every rehearsal and on demo day)
| DB | Command |
|---|---|
| SQLite | `rm -f lockin.db lockin.db-wal lockin.db-shm && alembic upgrade head && python -m app.data.seed` |
| Local Postgres | `psql -h localhost -U postgres -c "DROP DATABASE lockin WITH (FORCE);" -c "CREATE DATABASE lockin OWNER lockin;"` then migrate + seed (or `alembic downgrade base && alembic upgrade head && python -m app.data.seed`) |
| Docker | `docker compose down -v && docker compose up --build` |

### Troubleshooting
| Symptom | Cause / fix |
|---|---|
| `JWT_SECRET is missing or too short` | Set it in `.env` (16+ chars; 32+ avoids PyJWT's key-length warning). |
| `relation "users" does not exist` / `no such table` | You skipped `alembic upgrade head` for that DB. |
| `connection refused` | Postgres not running or wrong port. |
| `password authentication failed` | Wrong user/password in `DATABASE_URL`. |
| `cannot drop the currently open database` | Connect to `postgres`, not `lockin`, or use `WITH (FORCE)`. |
| Tables missing in pgAdmin while the app works | App is on SQLite; check `get_database_url()`, fix `.env`, `unset DATABASE_URL`. |
| Login 401 with the right password | DB seeded with a different `SEED_PASSWORD`; reset + reseed. |
| `a_demo_soon` cancel returns 200 / slot 409 `slot_in_past` | Seed is stale (dated relative to seed time); reseed. |
| `Address already in use` | Something on 8000 (old uvicorn or compose). `lsof -i :8000`. |
| `test_concurrency.py` FAIL with fewer than 10 responses | Server not reachable, or the DB isn't seeded. |

### 5-minute demo script
1. 30 s pitch: "Other tools book a tutor. LockIn is a closed-loop campus credit system where tutoring is the first merchant."
2. `/docs` + `openapi.yaml`; open `routes.py` (thin) then `services.py::_book` (rules) then `repositories.py::reserve` (the lock).
3. Idempotent booking (k1 twice); IDOR 403; forged token 401; 24h rule 409.
4. `python test_concurrency.py`: 1×201, 9×409, version 2, 1 credit.
5. Show `psql`: the one booked row with `version = 2`.

---

## v) Submission checklist

**Milestone / final repo (GitHub, instructor + TA as collaborators, tag `final`):**
`README.md`, `openapi.yaml`, `.gitignore`, `.env.example`, `requirements.txt`, `pytest.ini`, `alembic.ini`, `alembic/` (env + 001 + 002), `app/` (all three layers), `frontend/`, `tests/`, `test_concurrency.py`, `scripts/` (`export_openapi.py`, `demo_curl.sh`), `Dockerfile`, `.dockerignore`, `docker-compose.yml`, plus the git history.

**Never commit:** `.env`, `lockin.db*`, `.venv/`, `Proposal Files/`.

**Personal, not for graders:** this file and `REMAINING_WORK.md`. Both are currently tracked by git, so they are visible on GitHub. To keep them local-only:
```bash
git rm --cached PERSONAL_GUIDE.md REMAINING_WORK.md
printf 'PERSONAL_GUIDE.md\nREMAINING_WORK.md\n' >> .gitignore
git commit -m "chore: keep personal study notes out of the repository"
```
(They stay in old commits; that's harmless.)

**Final (Dec 3), separate from the repo:** PDF report (5-7 pages, sections in handout §6.2 incl. the AI collaboration log), 2-3 slides, and the Moodle submission of the repo URL. These need the remaining features first; see `REMAINING_WORK.md`.
