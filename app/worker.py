"""Outbox worker - the background process that talks to the foreign notification service.

Composition root for the worker (like app/main.py is for the API):
wires the SQL unit of work + the HTTP notifier into the domain's OutboxRelay.

    python -m app.worker            # poll forever (Ctrl+C / SIGTERM to stop)
    python -m app.worker --once     # deliver what is due now, print a summary, exit

Config: DATABASE_URL, NOTIFIER_URL, NOTIFIER_TIMEOUT_SECONDS, NOTIFY_MAX_ATTEMPTS,
NOTIFY_BACKOFF_SECONDS, NOTIFY_MAX_BACKOFF_SECONDS, WORKER_POLL_SECONDS.
"""
import argparse
import logging
import signal
import threading

from app.config import get_worker_settings
from app.data.database import make_engine, make_session_factory
from app.data.notifier import HttpNotifier
from app.data.repositories import SqlAlchemyUnitOfWork
from app.domain.relay import OutboxRelay

log = logging.getLogger("lockin.worker")


def build_relay() -> tuple[OutboxRelay, float]:
    s = get_worker_settings()
    session_factory = make_session_factory(make_engine(s.database_url))
    relay = OutboxRelay(lambda: SqlAlchemyUnitOfWork(session_factory),
                        HttpNotifier(s.notifier_url, s.notifier_timeout),
                        max_attempts=s.max_attempts, base_delay=s.base_delay,
                        max_delay=s.max_delay)
    log.info("worker started: notifier=%s timeout=%ss max_attempts=%s backoff=%ss",
             s.notifier_url, s.notifier_timeout, s.max_attempts, s.base_delay)
    return relay, s.poll_seconds


def main() -> None:
    ap = argparse.ArgumentParser(description="LockIn outbox worker")
    ap.add_argument("--once", action="store_true", help="process due messages once and exit")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    relay, poll = build_relay()

    if args.once:
        stats = relay.run_once()
        print(f"sent={stats.sent} retried={stats.retried} dead={stats.dead} skipped={stats.skipped}")
        return

    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    while not stop.is_set():
        try:
            relay.run_once()
        except Exception:  # e.g. database briefly unavailable: log and keep polling
            log.exception("worker iteration failed")
        stop.wait(poll)
    log.info("worker stopped")


if __name__ == "__main__":
    main()
