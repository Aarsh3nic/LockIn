"""Global ledger audit. Named test_zz_* so pytest runs it LAST, after every other test
(including the concurrency races) has moved credits around."""
import os

from sqlalchemy import create_engine, func, select

from app.data.orm import CreditTransactionRow, UserRow


def test_every_balance_equals_its_ledger():
    engine = create_engine(os.environ["DATABASE_URL"])
    with engine.connect() as c:
        sums = dict(c.execute(select(CreditTransactionRow.user_id, func.sum(CreditTransactionRow.amount))
                              .group_by(CreditTransactionRow.user_id)).all())
        last = {}
        for uid, bal in c.execute(select(CreditTransactionRow.user_id, CreditTransactionRow.balance_after)
                                  .order_by(CreditTransactionRow.id)).all():
            last[uid] = bal
        users = c.execute(select(UserRow.id, UserRow.credits)).all()
    engine.dispose()
    mismatches = [(uid, credits, sums.get(uid, 0), last.get(uid, 0)) for uid, credits in users
                  if credits != sums.get(uid, 0) or credits != last.get(uid, 0)]
    assert not mismatches, mismatches
