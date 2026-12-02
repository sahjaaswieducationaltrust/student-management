"""Re-date fee schedules of children who joined after the session started.

Fee plans are saved on each child when they are enrolled. Plans made before
schedules honoured the admission date start in April even for a child who
joined in November, so the months before they joined show up as overdue (and a
monthly daycare child is billed for months they were not there).

This rebuilds the instalment dates from the admission date. The agreed total
is kept exactly; payments and receipts are not touched, and children who were
already on the rolls when the session began are left alone. A next-due date set
at the desk still applies afterwards.

Runs as a dry run unless you pass --apply:

    backend\\.venv\\Scripts\\python.exe backend/scripts/redate_fee_plans.py
    backend\\.venv\\Scripts\\python.exe backend/scripts/redate_fee_plans.py --apply
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pymongo import MongoClient  # noqa: E402

from app.config import settings  # noqa: E402  (needs the sys.path line above)
from app.services.fees import as_date, joined_midyear, redate_plan, summarise  # noqa: E402
from app.utils import encode_dates, money, now_utc  # noqa: E402


def _schedule(plan: dict) -> list[tuple]:
    return [(as_date(i.get("due_date")), money(i.get("amount"))) for i in plan.get("installments", [])]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the changes")
    args = parser.parse_args()

    client = MongoClient(settings.mongodb_uri, tz_aware=True)
    db = client[settings.mongodb_db]

    paid: dict[str, float] = {
        row["_id"]: money(row["total"])
        for row in db.payments.aggregate(
            [
                {"$match": {"cancelled": {"$ne": True}}},
                {"$group": {"_id": "$student_id", "total": {"$sum": "$amount"}}},
            ]
        )
    }

    changed = 0
    overdue_before = overdue_after = 0.0
    for student in db.students.find({"fee_plan": {"$ne": None}}):
        plan = student["fee_plan"]
        sid = str(student["_id"])
        override = student.get("next_due_override")
        before = summarise(plan, paid.get(sid, 0.0), override)
        overdue_before += before["overdue_amount"]

        if not joined_midyear(student.get("admission_date"), plan.get("academic_year")):
            overdue_after += before["overdue_amount"]
            continue

        new_plan = redate_plan(plan, student.get("admission_date"))
        after = summarise(new_plan, paid.get(sid, 0.0), override)
        overdue_after += after["overdue_amount"]
        if _schedule(new_plan) == _schedule(plan):
            continue

        assert money(new_plan["net_payable"]) == money(plan.get("net_payable", 0)), sid
        changed += 1
        name = " ".join(filter(None, [student.get("first_name"), student.get("last_name")]))
        nd = after["next_due"]
        print(
            f"{name:32} joined {as_date(student['admission_date'])}  "
            f"instalments {len(plan.get('installments', []))} -> {len(new_plan['installments'])}  "
            f"overdue {before['overdue_amount']:>10,.2f} -> {after['overdue_amount']:>10,.2f}  "
            f"next due {nd['due_date'] if nd else '-'} {nd['balance'] if nd else ''}"
        )
        if args.apply:
            db.students.update_one(
                {"_id": student["_id"]},
                {"$set": {"fee_plan": encode_dates(new_plan), "updated_at": now_utc()}},
            )

    print(
        f"\n{changed} plan(s) {'re-dated' if args.apply else 'would be re-dated'}. "
        f"Total overdue {overdue_before:,.2f} -> {overdue_after:,.2f}"
    )
    if not args.apply and changed:
        print("Dry run only - nothing was written. Re-run with --apply to save.")
    client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
