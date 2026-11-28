"""OutboxRelay - delivers outbox messages to the foreign notification service.

Runs in the background worker (app/worker.py), never inside an HTTP request.

Per message:
  1. CLAIM it in a short transaction: conditional UPDATE that bumps `attempts` and pushes
     `next_attempt_at` forward by a lease. Only one worker can win the claim; if a worker
     crashes mid-call, the lease expires and the message is retried.
  2. CALL the foreign service OUTSIDE any database transaction (a slow call must never hold
     locks), with the message's Idempotency-Key so a repeated delivery is de-duplicated.
  3. RECORD the outcome in a second short transaction:
       success                          -> status 'sent'
       transient error, attempts left   -> retry later with exponential backoff + jitter
       permanent error / out of retries -> status 'dead' + row in dead_letters
                                           (FAILED_MANUAL_AUDIT: a human decides)
The booking itself is never rolled back: a notification failure is not a booking failure.
"""
from __future__ import annotations

import logging
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

from app.context import correlation_id

from .exceptions import NotificationError
from .models import OutboxMessage, utcnow
from .ports import Notifier, UnitOfWork

log = logging.getLogger("lockin.relay")


@dataclass
class RelayStats:
    sent: int = 0
    retried: int = 0
    dead: int = 0
    skipped: int = 0
    events: list[str] = field(default_factory=list)


class OutboxRelay:
    def __init__(self, uow_factory: Callable[[], UnitOfWork], notifier: Notifier, *,
                 max_attempts: int = 5, base_delay: float = 2.0, max_delay: float = 60.0,
                 lease_seconds: float = 30.0, clock: Callable[[], datetime] = utcnow,
                 rng: Callable[[], float] = random.random):
        self._uow_factory = uow_factory
        self._notifier = notifier
        self.max_attempts = max_attempts
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.lease = timedelta(seconds=lease_seconds)
        self._clock = clock
        self._rng = rng

    def backoff(self, attempt: int) -> timedelta:
        """Exponential backoff with jitter: base * 2^(attempt-1), capped, scaled by 50-100%."""
        delay = min(self.max_delay, self.base_delay * (2 ** (attempt - 1)))
        return timedelta(seconds=delay * (0.5 + self._rng() / 2))

    def run_once(self, limit: int = 20) -> RelayStats:
        stats = RelayStats()
        with self._uow_factory() as uow:
            due = uow.outbox.due(self._clock(), limit)
        for message in due:
            self._deliver(message, stats)
        return stats

    def _deliver(self, msg: OutboxMessage, stats: RelayStats) -> None:
        now = self._clock()
        with self._uow_factory() as uow:                      # 1. claim
            if not uow.outbox.claim(msg.id, msg.attempts, now, now + self.lease):
                stats.skipped += 1                             # another worker has it
                return
            uow.commit()
        attempt = msg.attempts + 1
        correlation_id.set(msg.correlation_id)   # worker logs carry the original request's id
        ctx = {"outbox_id": msg.id, "event": msg.event_type.value, "attempt": attempt,
               "correlation_id": msg.correlation_id}
        try:                                                   # 2. call (no transaction open)
            self._notifier.send(msg.event_type.value, msg.payload, msg.idempotency_key,
                                msg.correlation_id)
        except NotificationError as exc:
            self._failed(msg, attempt, str(exc), exc.permanent, stats, ctx)
            return
        except Exception as exc:  # adapter bug or unexpected error: treat as transient
            self._failed(msg, attempt, f"unexpected: {exc!r}", False, stats, ctx)
            return
        with self._uow_factory() as uow:                      # 3a. success
            uow.outbox.mark_sent(msg.id, self._clock())
            uow.commit()
        stats.sent += 1
        stats.events.append(f"sent #{msg.id}")
        log.info("notification sent", extra=ctx)

    def _failed(self, msg: OutboxMessage, attempt: int, error: str, permanent: bool,
                stats: RelayStats, ctx: dict) -> None:
        error = error[:500]
        now = self._clock()
        with self._uow_factory() as uow:                      # 3b. retry or dead-letter
            if permanent or attempt >= self.max_attempts:
                uow.outbox.bury(msg.id, error, now)
                stats.dead += 1
                stats.events.append(f"dead #{msg.id}")
                log.error("notification dead-lettered (FAILED_MANUAL_AUDIT): %s", error, extra=ctx)
            else:
                at = now + self.backoff(attempt)
                uow.outbox.schedule_retry(msg.id, at, error)
                stats.retried += 1
                stats.events.append(f"retry #{msg.id}")
                log.warning("notification failed, retry at %s: %s", at.isoformat(), error, extra=ctx)
            uow.commit()
