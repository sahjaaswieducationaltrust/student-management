"""Record each month's salaries as paid once the 1st of the month has passed.

Salaries are paid on the 1st, so after that date the month's salary allowance
is no longer a forecast. Every active employee with a saved salary gets one
paid salary expense per month, dated the 1st (or their joining date if they
joined mid-month), with the advance recoveries that are due, exactly as if
the desk had pressed "Record payment".

Careful by design, because these are real amounts:

* only months from ``settings.salary_autopay_from`` onwards are touched;
* a month that already has *any* salary entry for the employee (paid, planned,
  partial or cancelled) is left for the desk to settle by hand;
* each automatic entry carries ``auto_salary_key`` (unique index), so it is
  never posted twice, and cancelling one does not make it come back;
* entries go through the same transaction and advance-recovery code as a
  manual salary payment.
"""
import asyncio
import logging
import time
from datetime import date

from pymongo.errors import DuplicateKeyError

from ..config import settings
from ..utils import money, now_utc, serialize
from .advances import lock_employee, payroll_transaction, prepare_salary
from .finance import academic_period, as_date, payroll_people, salary_allowances
from .payments import day_start

log = logging.getLogger("preschool.salary_autopay")

AUTO_NOTE = "Recorded automatically: salaries are paid on the 1st of the month."


def auto_key(employee_key: str, salary_month: str) -> str:
    return f"{employee_key}:{salary_month}"


def _touched_months(recorded: list[dict], people: list[dict]) -> set[tuple[str, str]]:
    """(employee_key, salary_month) pairs with any salary entry at all, cancelled included."""
    names: dict[str, list[str]] = {}
    for person in people:
        names.setdefault(person["payee"].strip().casefold(), []).append(person["employee_key"])
    touched = set()
    for entry in recorded:
        if entry.get("category") != "salary" or not entry.get("salary_month"):
            continue
        key = entry.get("employee_key")
        if not key:
            candidates = names.get((entry.get("payee") or "").strip().casefold(), [])
            key = candidates[0] if len(candidates) == 1 else None
        if key:
            touched.add((key, entry["salary_month"]))
    return touched


async def due_salaries(db, today: date | None = None) -> list[dict]:
    """Salary allowances that should now be recorded as paid (nothing is written)."""
    first_month = settings.salary_autopay_from
    if not first_month:
        return []
    today = today or date.today()
    recorded = [serialize(r) for r in await db.expenses.find({}).to_list(None)]
    people = await payroll_people(db)
    touched = _touched_months(recorded, people)
    salaries = {p["employee_key"]: p["salary"] for p in people}
    start, end = academic_period()
    rows = [
        r for r in salary_allowances(people, recorded, start, end)
        if r["salary_month"] >= first_month
        and as_date(r["paid_on"]) <= today
        and (r["employee_key"], r["salary_month"]) not in touched
        # untouched month: the allowance is the employee's full saved salary
        and money(r["amount"]) == money(salaries.get(r["employee_key"], 0))
    ]
    # Oldest first, so advance recoveries are applied in month order.
    return sorted(rows, key=lambda r: (r["salary_month"], as_date(r["paid_on"]), r["employee_key"]))


async def post_due_salaries(db, today: date | None = None) -> list[dict]:
    """Write the due salaries as paid expenses. Returns the entries created."""
    created = []
    for row in await due_salaries(db, today):
        key = auto_key(row["employee_key"], row["salary_month"])

        async def post(session=None, row=row, key=key):
            await lock_employee(db, row["employee_key"], session)
            # Re-check inside the transaction: the desk may have just recorded it.
            if await db.expenses.find_one({"auto_salary_key": key}, session=session):
                return None
            if await db.expenses.find_one(
                {"category": "salary", "employee_key": row["employee_key"],
                 "salary_month": row["salary_month"]}, session=session):
                return None
            doc = {
                "description": f"{row['salary_month']} salary",
                "category": "salary",
                "amount": money(row["amount"]),
                "paid_on": day_start(as_date(row["paid_on"])),
                "payee": row["payee"],
                "salary_month": row["salary_month"],
                "rent_month": None,
                "mode": row.get("mode") or "bank_transfer",
                "reference": "",
                "notes": AUTO_NOTE,
                "status": "paid",
                "employee_key": row["employee_key"],
                "advance_recoveries": [],
                "advance_deduction": 0,
                "net_paid": money(row["amount"]),
            }
            doc = await prepare_salary(db, doc, session)
            doc.update(cancelled=False, created_at=now_utc(), created_by="system",
                       automatic_payment=True, auto_salary_key=key)
            result = await db.expenses.insert_one(doc, session=session)
            doc["_id"] = result.inserted_id
            return serialize(doc)

        try:
            entry = await payroll_transaction(db, post)
        except DuplicateKeyError:
            entry = None  # another request posted it a moment ago
        if entry:
            created.append(entry)
    if created:
        log.info("Recorded %d salary payment(s) automatically", len(created))
    return created


_lock = asyncio.Lock()
_last_run: tuple[date, float] | None = None
RECHECK_SECONDS = 600  # new staff or salary changes are picked up within 10 minutes


async def ensure_salaries_posted(db, today: date | None = None) -> None:
    """Post due salaries, at most every few minutes per process; never fails the page."""
    global _last_run
    today = today or date.today()

    def fresh() -> bool:
        return (_last_run is not None and _last_run[0] == today
                and time.monotonic() - _last_run[1] < RECHECK_SECONDS)

    if fresh():
        return
    async with _lock:
        if fresh():
            return
        try:
            await post_due_salaries(db, today)
            _last_run = (today, time.monotonic())
        except Exception:  # a payroll hiccup must not take the expenses page down
            log.exception("Automatic salary posting failed; will retry on the next request")


def reset_guard() -> None:
    """Let the next request check again straight away (tests, payroll edits)."""
    global _last_run
    _last_run = None
