# LockIn - what is DONE vs. what REMAINS

(Give this file back to the assistant to continue the project. Deadline: code freeze Dec 3, demo Dec 1-3.)

## Done for the Week 9 milestone (verified: 25 pytest tests pass on SQLite AND PostgreSQL; race demo 1x201 + 9x409 on both)
- OpenAPI 3.1 contract (`openapi.yaml` + `/docs`), Idempotency-Key on book + complete, RFC 9457 errors
- 3 layers: `app/interface`, `app/domain`, `app/data` (+ `ports.py`), architecture test
- Alembic 001 (schema) + 002 (`version` column); PostgreSQL + SQLite; Docker Compose (API + Postgres)
- Optimistic locking on slot book / edit / delete; credits atomic debit; DB unique index "one live appointment per slot"
- JWT login/auth; ownership checks in services (IDOR -> 403); 24h cancel rule; tutor-only slot ops
- Seed data, minimal HTML test console, `test_concurrency.py`, `scripts/demo_curl.sh` (16 curl scenarios), README, PERSONAL_GUIDE
- Re-verified 2026-11-28 on SQLite: 25 tests pass, contract up to date, curl walkthrough + race demo PASS
- Note: Docker files were written but not executed in the build sandbox - run `docker compose up --build` once yourself.

## REMAINING (all required by the handout for the final submission)

| # | Item | Handout chapter | Notes / where |
|---|---|---|---|
| 0 | **Credit ledger** (do first) | differentiation | Designed in `Proposal Files/PROJECT_HANDOFF.md` section 9.0: migration `003_credit_ledger`, `GET /users/me/credits/history`, UI panel, `scripts/show_ledger.py --check` |
| 1 | **Foreign service + outbox** | Ch. 9 | Migration `004`: `outbox` + `dead_letter` tables. Write `SESSION_BOOKED` outbox row inside `_book()` transaction (services.py). Separate mock notification HTTP service (`POST /notify`, can fail/time out on demand). Background worker: poll outbox, retry with exponential backoff, idempotency key on the call, permanent failure -> `FAILED_MANUAL_AUDIT`, never roll back the booking. Add worker + mock as compose containers |
| 2 | **Backward-compatible contract change** | Ch. 3 | `blockCount` (1-4 contiguous slots, default 1) on `POST /slots/{id}/appointments`; update schemas, service (reserve N contiguous slots atomically, N credits), `openapi.yaml`, tests; keep old clients working |
| 3 | **Health checks** | Ch. 10-11 | `GET /health/live` (process up), `GET /health/ready` (DB reachable); compose healthcheck |
| 4 | **Structured logs + correlation id** | Ch. 10-11 | Middleware: read/generate `X-Correlation-ID`, JSON logs, return header, pass into worker logs |
| 5 | **Stability measure** | Ch. 12 | Rate limit `POST /slots/{id}/appointments` (proposal choice); plus retry/backoff in worker |
| 6 | **Contract conformance check** | Sec. 4 | Test that runs the live service against `openapi.yaml` (e.g. schemathesis or jsonschema validation of responses) |
| 7 | Dockerfile polish | Ch. 10 | non-root already; add HEALTHCHECK; confirm no debug mode |
| 8 | **PDF report (5-7 pages)** | Sec. 6.2 | Overview, contract + error model + the backward-compatible change, architecture diagram, data model/concurrency, foreign integration + failure handling, security self-review (IDOR), **AI collaboration log (3-5 examples)**, limitations, run instructions |
| 9 | **Slides (2-3)** | Sec. 6.3 | product, architecture, hardest problem |
| 10 | Failure + security demo script | Sec. 6.3 | show notification failure handled gracefully + a rejected forged token |
| 11 | Git tag `final` | Sec. 6.1 | `git tag final && git push --tags`; add instructor + TA as collaborators; push to GitHub |
| 12 | Optional hardening | - | Expire/clean old idempotency rows; login throttling; token refresh |

## Known design decisions worth remembering
- Slot removal is a soft delete (`status='removed'`) so appointment history keeps valid foreign keys.
- Cancelling refunds the credit and reopens the slot (version bumps again: open v1 -> booked v2 -> open v3).
- Idempotency records are per (user, key); the same key reused for a different operation -> 422 `idempotency_key_reused`.
- Proposal said migration 002 also adds outbox tables; here 002 only adds `version` (matches the action plan) and the outbox moves to 004 (003 = credit ledger).
