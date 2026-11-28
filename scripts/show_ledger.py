"""Print the credit ledger, or reconcile it against user balances (staff tool).

    python scripts/show_ledger.py                     # every ledger row, oldest first
    python scripts/show_ledger.py --user student_a    # one user's rows
    python scripts/show_ledger.py --check             # reconcile: exit 1 on any mismatch

Reads the database from DATABASE_URL (same as the app). Read-only.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import create_engine, func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.config import get_database_url  # noqa: E402
from app.data.orm import CreditTransactionRow, UserRow  # noqa: E402


def show(conn, username: str | None) -> int:
    stmt = (select(CreditTransactionRow, UserRow.username)
            .join(UserRow, CreditTransactionRow.user_id == UserRow.id)
            .order_by(CreditTransactionRow.id))
    if username:
        if conn.scalar(select(UserRow.id).where(UserRow.username == username)) is None:
            print(f"No user named {username!r}")
            return 1
        stmt = stmt.where(UserRow.username == username)
    rows = conn.execute(stmt).all()
    print(f"{'id':>5}  {'when (UTC)':<19}  {'user':<11} {'reason':<10} {'amount':>6} {'balance':>7}  appointment")
    print("-" * 80)
    for tx, name in rows:
        when = tx.created_at.strftime("%Y-%m-%d %H:%M:%S")
        print(f"{tx.id:>5}  {when:<19}  {name:<11} {tx.reason:<10} {tx.amount:>+6} "
              f"{tx.balance_after:>7}  {tx.appointment_id or ''}")
    print(f"\n{len(rows)} row(s)")
    return 0


def check(conn) -> int:
    sums = dict(conn.execute(select(CreditTransactionRow.user_id, func.sum(CreditTransactionRow.amount))
                             .group_by(CreditTransactionRow.user_id)).all())
    last = {}
    for uid, bal in conn.execute(select(CreditTransactionRow.user_id, CreditTransactionRow.balance_after)
                                 .order_by(CreditTransactionRow.id)).all():
        last[uid] = bal
    issued = conn.scalar(select(func.coalesce(func.sum(CreditTransactionRow.amount), 0))
                         .where(CreditTransactionRow.reason == "allocation"))
    bad = 0
    print(f"{'user':<11} {'balance':>7} {'ledger sum':>10} {'last balance_after':>18}  result")
    print("-" * 62)
    for uid, name, credits in conn.execute(select(UserRow.id, UserRow.username, UserRow.credits)
                                           .order_by(UserRow.username)).all():
        s, lb = sums.get(uid, 0), last.get(uid, 0)
        ok = credits == s == lb
        bad += not ok
        print(f"{name:<11} {credits:>7} {s:>10} {lb:>18}  {'OK' if ok else 'MISMATCH'}")
    total = conn.scalar(select(func.coalesce(func.sum(UserRow.credits), 0)))
    print(f"\nCredits allocated by the institution: {issued}; credits held by all users: {total}")
    print("RESULT:", "ledger reconciles" if bad == 0 else f"{bad} mismatch(es)")
    return 0 if bad == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--user", help="username to filter on, e.g. student_a")
    ap.add_argument("--check", action="store_true", help="reconcile ledger against balances")
    args = ap.parse_args()
    engine = create_engine(get_database_url())
    try:
        with Session(engine) as conn:  # read-only: never committed
            return check(conn) if args.check else show(conn, args.user)
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
