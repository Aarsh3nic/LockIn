"""Operator tool for the notification outbox (the "human step" for failed deliveries).

    python scripts/outbox.py                 # status counts + the latest 20 messages
    python scripts/outbox.py --dead          # dead letters awaiting manual audit
    python scripts/outbox.py --requeue 7     # re-drive outbox message 7 (after fixing the cause)

Reads DATABASE_URL like the app.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import func, select  # noqa: E402

from app.config import get_database_url  # noqa: E402
from app.data.database import make_engine, make_session_factory  # noqa: E402
from app.data.orm import OutboxRow  # noqa: E402
from app.data.repositories import SqlAlchemyUnitOfWork  # noqa: E402
from app.domain.models import utcnow  # noqa: E402


def overview(uow) -> int:
    counts = dict(uow.session.execute(select(OutboxRow.status, func.count()).group_by(OutboxRow.status)).all())
    print("Outbox:", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "empty")
    rows = uow.session.scalars(select(OutboxRow).order_by(OutboxRow.id.desc()).limit(20)).all()
    print(f"\n{'id':>4}  {'event':<18} {'appointment':<13} {'status':<8} {'tries':>5}  last error")
    print("-" * 78)
    for r in rows:
        print(f"{r.id:>4}  {r.event_type:<18} {r.aggregate_id:<13} {r.status:<8} {r.attempts:>5}  "
              f"{(r.last_error or '')[:30]}")
    return 0


def dead(uow) -> int:
    letters = uow.outbox.list_dead()
    if not letters:
        print("No dead letters.")
        return 0
    print(f"{'outbox':>6}  {'event':<18} {'appointment':<13} {'tries':>5}  {'audit status':<20} last error")
    print("-" * 95)
    for d in letters:
        print(f"{d.outbox_id:>6}  {d.event_type:<18} {d.payload.get('appointmentId', ''):<13} "
              f"{d.attempts:>5}  {d.audit_status:<20} {(d.last_error or '')[:40]}")
    return 0


def requeue(uow, message_id: int) -> int:
    if not uow.outbox.requeue(message_id, utcnow()):
        print(f"Message {message_id} is not dead (or does not exist); nothing requeued.")
        return 1
    uow.commit()
    print(f"Message {message_id} requeued; the worker will deliver it on its next poll.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dead", action="store_true", help="list dead letters")
    ap.add_argument("--requeue", type=int, metavar="ID", help="requeue a dead outbox message")
    args = ap.parse_args()
    with SqlAlchemyUnitOfWork(make_session_factory(make_engine(get_database_url()))) as uow:
        if args.requeue is not None:
            return requeue(uow, args.requeue)
        return dead(uow) if args.dead else overview(uow)


if __name__ == "__main__":
    sys.exit(main())
