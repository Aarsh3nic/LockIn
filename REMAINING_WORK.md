# LockIn - what is DONE vs. what REMAINS

Deadline: code freeze + report Dec 3; demo and oral defense Dec 1-3.

## Done (verified 2026-11-28)
- 69 pytest tests pass on SQLite **and** PostgreSQL 16; `check_contract.py` 14/14 operations, 0 violations.
- `docker compose up --build` verified end to end: api/db/notifier healthy, worker delivering, race demo PASS, ledger reconciles.

| # | Item | Where |
|---|---|---|
| 0 | Credit ledger (migration 003, history endpoint, UI panel, `show_ledger.py --check`) | `services._record`, `repositories.SqlCreditLedgerRepository` |
| 1 | Foreign service + transactional outbox + worker + dead letter + requeue | `domain/relay.py`, `data/notifier.py`, `app/worker.py`, `mock_notifier/`, `scripts/outbox.py`, migration 004 |
| 2 | Backward-compatible change: optional `blockCount` (v1.1) | `services._book/_following_slots`, `schemas.BookingRequest/ReceiptOut` |
| 3 | Health checks `/health/live`, `/health/ready` + Docker HEALTHCHECK | `routes.py`, `services.check_ready`, `Dockerfile` |
| 4 | JSON logs + `X-Correlation-ID` through request → outbox → worker → provider | `context.py`, `logging_config.py`, `interface/middleware.py` |
| 5 | Rate limit on booking (429 + Retry-After) | `interface/rate_limit.py` |
| 6 | Contract conformance (live script + every test response validated) | `scripts/check_contract.py`, `tests/test_zz_contract.py`, `interface/openapi.py` |
| 7 | Compose: api + worker + notifier + db | `docker-compose.yml` |
| 10 | Failure + security demo script | `scripts/demo_failure.sh` |

## REMAINING
| # | Item | Notes |
|---|---|---|
| 8 | **PDF report (5-7 pages)** | Draft prepared outside the repo; review it, personalise the AI collaboration log, export to PDF |
| 9 | **Slides (2-3)** | product, architecture, hardest problem |
| 11 | Push + tag `final` | `git push && git tag final && git push --tags`; add instructor + TA as collaborators; submit URL on Moodle |
| - | Rehearse | reseed, run `demo_failure.sh`, `test_concurrency.py`, a live change |
| 12 | Optional hardening | purge old idempotency/outbox rows, login throttling, token refresh, student confirmation of completion |
