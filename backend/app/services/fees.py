"""Fee plan generation and ledger arithmetic.

A student's *fee plan* is an embedded snapshot on the student document:

    fee_plan = {
        academic_year, items[], installments[], gross, discount,
        discount_reason, net_payable, generated_at
    }

Invariant: ``sum(installment.amount) == net_payable`` — the discount is spread
proportionally over the schedule when the plan is generated, so payments can be
allocated straight against the installments (first-due first).
"""

from datetime import date, timedelta
from typing import Any

from ..config import settings
from ..utils import money, now_utc

# how many times a component is charged across one academic year
OCCURRENCES: dict[str, int] = {
    "one_time": 1,
    "annual": 1,
    "term": 3,
    "quarterly": 4,
    "monthly": 12,
}

# month offsets from the start of the academic session
OFFSETS: dict[str, list[int]] = {
    "one_time": [0],
    "annual": [0],
    "term": [0, 4, 8],
    "quarterly": [0, 3, 6, 9],
    "monthly": list(range(12)),
}

# how many months one charge of a component pays for
PERIOD_MONTHS: dict[str, int] = {
    "one_time": 12,
    "annual": 12,
    "term": 4,
    "quarterly": 3,
    "monthly": 1,
}

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def academic_year_start(academic_year: str | None = None) -> date:
    """First day of the session, e.g. "2026-27" -> 2026-04-01."""
    ay = academic_year or settings.academic_year
    try:
        year = int(str(ay).split("-")[0])
    except (ValueError, IndexError):
        year = date.today().year
    return date(year, max(1, min(12, settings.session_start_month)), 1)


def _shift_month(anchor: date, months: int) -> date:
    total = anchor.month - 1 + months
    return date(anchor.year + total // 12, total % 12 + 1, 1)


def joined_midyear(start_on: Any, academic_year: str | None = None) -> date | None:
    """The joining date when a child started after the session had begun.

    Returns ``None`` for children who were already on the rolls on day one (or
    whose date falls outside this session), so their schedule stays anchored
    to the start of the year.
    """
    joined = as_date(start_on)
    if joined is None:
        return None
    anchor = academic_year_start(academic_year)
    if anchor < joined < _shift_month(anchor, 12):
        return joined
    return None


def build_installments(
    components: list[dict[str, Any]],
    academic_year: str | None = None,
    start_on: Any = None,
) -> list[dict[str, Any]]:
    """Expand fee components into a dated installment schedule.

    A child who joins mid-year is not billed for the months before they came:
    charges whose period ended before ``start_on`` are dropped, and the charge
    for the period they joined in falls due on the joining date itself. One-time
    and annual fees therefore fall due on the day the child joins, not back in
    April.
    """
    anchor = academic_year_start(academic_year)
    joined = joined_midyear(start_on, academic_year)
    buckets: dict[date, list[dict[str, Any]]] = {}

    for comp in components:
        amount = money(comp.get("amount"))
        if amount <= 0:
            continue
        freq = comp.get("frequency", "annual")
        span = PERIOD_MONTHS.get(freq, 12)
        for offset in OFFSETS.get(freq, [0]):
            due = _shift_month(anchor, offset)
            if joined is not None:
                if _shift_month(anchor, offset + span) <= joined:
                    continue  # this period was over before the child joined
                due = max(due, joined)
            buckets.setdefault(due, []).append(
                {"name": comp.get("name", "Fee"), "amount": amount, "frequency": freq}
            )

    schedule = []
    for due in sorted(buckets):
        items = buckets[due]
        schedule.append(
            {
                "label": f"{_MONTHS[due.month - 1]} {due.year}",
                "due_date": due,
                "amount": money(sum(i["amount"] for i in items)),
                "items": items,
            }
        )
    return schedule


def scale_installments(
    installments: list[dict[str, Any]],
    gross: float,
    net: float,
    academic_year: str | None = None,
    start_on: Any = None,
) -> list[dict[str, Any]]:
    """Rescale the schedule so ``sum(installment.amount) == net``.

    The agreed fee is a negotiated total, so the concession (or the extra) is
    spread proportionally over the whole year rather than dumped on month one.
    The last row absorbs rounding drift, which keeps the invariant exact.
    """
    net = money(max(0.0, net))

    if not installments:
        # The class has no fee structure, but a total was agreed anyway — put it
        # in a single instalment at the start of the session.
        if net <= 0:
            return []
        due = joined_midyear(start_on, academic_year) or academic_year_start(academic_year)
        return [
            {
                "label": f"{_MONTHS[due.month - 1]} {due.year}",
                "due_date": due,
                "amount": net,
                "items": [{"name": "Agreed fee", "amount": net, "frequency": "annual"}],
            }
        ]

    # Instalments are rounded to whole rupees so parents get clean figures;
    # the final row absorbs the remainder, keeping the total exact.
    if gross <= 0:
        share = float(int(net / len(installments)))
        for inst in installments[:-1]:
            inst["amount"] = share
        installments[-1]["amount"] = money(net - share * (len(installments) - 1))
        return installments

    factor = net / gross
    running = 0.0
    for inst in installments[:-1]:
        inst["amount"] = float(round(inst["amount"] * factor))
        running = money(running + inst["amount"])
    installments[-1]["amount"] = money(max(0.0, net - running))
    return installments


# How the parents agreed to pay the total. ``None`` (older plans) means the
# schedule follows the class fee structure's own frequencies.
PAYMENT_SCHEDULES: dict[str, int | None] = {
    "full": 1,
    "installments_2": 2,
    "installments_3": 3,
    "installments_4": 4,
    "monthly": None,  # one per month left in the session
}

# Not split from a total: each month is charged only once it has started, and
# only if the child is attending (daycare). See month_to_month_plan().
MONTH_TO_MONTH = "month_to_month"

PAYMENT_SCHEDULE_LABELS: dict[str, str] = {
    MONTH_TO_MONTH: "Month by month",
    "full": "Full payment",
    "installments_2": "2 instalments",
    "installments_3": "3 instalments",
    "installments_4": "4 instalments",
    "monthly": "Monthly",
}


def months_left(academic_year: str | None = None, start_on: Any = None) -> int:
    """Calendar months from the child's start month to the end of the session."""
    anchor = academic_year_start(academic_year)
    joined = joined_midyear(start_on, academic_year)
    if joined is None:
        return 12
    return 12 - ((joined.year - anchor.year) * 12 + joined.month - anchor.month)


def split_schedule(
    net: float,
    payment_schedule: str,
    academic_year: str | None = None,
    start_on: Any = None,
    monthly_amount: float | None = None,
) -> list[dict[str, Any]]:
    """Split the agreed total into the instalments the parents chose.

    For a monthly plan, ``monthly_amount`` fixes what is due each month; the
    first instalment then takes the rest of the total (a kit or one-time
    charge, or months before the monthly payments began).

    Instalments run from the child's start (the joining date, or the start of
    the session) to the end of the session and are spaced evenly across the
    months that are left: three instalments over a full year fall in Apr, Aug
    and Dec; two for a November joiner fall in Nov and Jan. A child cannot be
    given more instalments than there are months left. Amounts are whole
    rupees with the last one absorbing the remainder, so they add up exactly.
    """
    anchor = academic_year_start(academic_year)
    first_due = joined_midyear(start_on, academic_year) or anchor
    first_month = date(first_due.year, first_due.month, 1)
    span = months_left(academic_year, start_on)

    wanted = PAYMENT_SCHEDULES[payment_schedule]
    count = span if wanted is None else max(1, min(wanted, span))
    monthly = wanted is None

    share = float(int(net / count))
    fixed = money(monthly_amount) if monthly and monthly_amount else None
    if fixed is not None:
        first = money(net - fixed * (count - 1))
        if first < fixed:
            raise ValueError(
                f"{count} months of {fixed:,.2f} come to more than the agreed total of {net:,.2f}"
            )
    rows = []
    for n in range(count):
        offset = (n * span) // count
        due = first_due if n == 0 else _shift_month(first_month, offset)
        if fixed is not None:
            amount = first if n == 0 else fixed
        else:
            amount = share if n < count - 1 else money(net - share * (count - 1))
        label = f"{_MONTHS[due.month - 1]} {due.year}"
        # Receipts prefix the month ("Dec 2026 - Monthly fee"), so it is not repeated here.
        name = "Monthly fee" if monthly else (
            "Full fee" if count == 1 else f"Instalment {n + 1} of {count}"
        )
        rows.append(
            {
                "label": label,
                "due_date": due,
                "amount": amount,
                # Each row is a single charge; the plan's own payment_schedule
                # says how the total was split.
                "items": [{"name": name, "amount": amount,
                           "frequency": "monthly" if monthly else "one_time"}],
            }
        )
    return rows


# Admissions in the first months of the session (April to June, when schools
# reopen) count as joining at the start of the year rather than mid-term.
START_OF_YEAR_MONTHS = 3


def admission_timing(start_on: Any, academic_year: str | None = None) -> tuple[str, str]:
    """("start" | "midterm", label) for the list's Admission column."""
    joined = joined_midyear(start_on, academic_year)
    anchor = academic_year_start(academic_year)
    if joined is None or joined < _shift_month(anchor, START_OF_YEAR_MONTHS):
        return "start", "Start of year"
    return "midterm", f"Mid-term · {_MONTHS[joined.month - 1]} {joined.year}"


def payment_type_label(plan: dict[str, Any] | None) -> str | None:
    """What the list shows under "Payment type"."""
    if not plan:
        return None
    chosen = plan.get("payment_schedule")
    if chosen == MONTH_TO_MONTH:
        return "Month by month"
    if chosen in PAYMENT_SCHEDULE_LABELS:
        return PAYMENT_SCHEDULE_LABELS[chosen]
    # Older plans follow the class structure; describe what that produced.
    installments = plan.get("installments") or []
    if len(installments) <= 1:
        return "Full payment"
    items = plan.get("items") or []
    if items and all(i.get("frequency") == "monthly" for i in items):
        return "Monthly"
    return f"{len(installments)} instalments"


def _month_key(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def rate_for_month(plan: dict[str, Any], month: str) -> float:
    """The monthly amount in force for ``month`` (a rate change applies from its month on)."""
    rates = sorted(plan.get("rates") or [], key=lambda r: r["from"])
    amount = money(plan.get("monthly_amount", 0))
    for rate in rates:
        if rate["from"] <= month:
            amount = money(rate["amount"])
    return amount


def month_to_month_plan(
    monthly_amount: float,
    start_on: Any,
    academic_year: str | None = None,
    label: str = "Daycare fee",
    previous: dict[str, Any] | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """A plan billed one month at a time.

    Nothing is fixed for the year: a month is charged when it starts, months
    marked as not attending are skipped, and billing can be stopped. When an
    existing month-by-month plan is re-saved with a new amount, the new rate
    applies from the current month on, so months already charged keep theirs.
    """
    ay = academic_year or (previous or {}).get("academic_year") or settings.academic_year
    anchor = academic_year_start(ay)
    start = as_date(start_on) or anchor
    start = max(start, anchor)
    amount = money(max(0.0, monthly_amount))
    rates = [{"from": _month_key(start), "amount": amount}]
    skipped: list[str] = []
    billing_end = None
    if previous and previous.get("payment_schedule") == MONTH_TO_MONTH:
        rates = list(previous.get("rates") or rates)
        skipped = list(previous.get("skipped_months") or [])
        billing_end = previous.get("billing_end")
        this_month = _month_key(today or date.today())
        if rate_for_month(previous, this_month) != amount:
            rates = [r for r in rates if r["from"] < this_month]
            rates.append({"from": max(this_month, _month_key(start)), "amount": amount})
    plan = {
        "academic_year": ay,
        "items": [{"name": label, "amount": amount, "frequency": "monthly"}],
        "payment_schedule": MONTH_TO_MONTH,
        "monthly_amount": amount,
        "rates": rates,
        "billing_start": start,
        "skipped_months": sorted(set(skipped)),
        "billing_end": billing_end,
        "installments": [],
        "gross": 0.0,
        "agreed_total": 0.0,
        "discount": 0.0,
        "extra": 0.0,
        "discount_reason": label,
        "net_payable": 0.0,
        "generated_at": now_utc(),
    }
    return plan


def billed_months(plan: dict[str, Any], today: date | None = None) -> list[dict[str, Any]]:
    """Instalments of a month-by-month plan that have been charged by ``today``."""
    today = today or date.today()
    start = as_date(plan.get("billing_start")) or academic_year_start(plan.get("academic_year"))
    session_end = _shift_month(academic_year_start(plan.get("academic_year")), 12)
    last = plan.get("billing_end") or "9999-12"
    skipped = set(plan.get("skipped_months") or [])
    name = (plan.get("items") or [{}])[0].get("name") or "Monthly fee"
    rows = []
    month = date(start.year, start.month, 1)
    while month < session_end:
        due = max(month, start)
        key = _month_key(month)
        if due > today or key > last:
            break
        amount = rate_for_month(plan, key)
        if key not in skipped and amount > 0:
            rows.append({
                "label": f"{_MONTHS[month.month - 1]} {month.year}",
                "due_date": due,
                "amount": amount,
                "items": [{"name": name, "amount": amount, "frequency": "monthly"}],
            })
        month = _shift_month(month, 1)
    return rows


def next_month_preview(plan: dict[str, Any], today: date | None = None) -> dict[str, Any] | None:
    """The next charge a month-by-month plan will raise (not yet owed)."""
    today = today or date.today()
    start = as_date(plan.get("billing_start")) or academic_year_start(plan.get("academic_year"))
    session_end = _shift_month(academic_year_start(plan.get("academic_year")), 12)
    last = plan.get("billing_end") or "9999-12"
    skipped = set(plan.get("skipped_months") or [])
    month = max(date(today.year, today.month, 1), date(start.year, start.month, 1))
    while month < session_end:
        due = max(month, start)
        key = _month_key(month)
        if key > last:
            return None
        if due > today and key not in skipped and rate_for_month(plan, key) > 0:
            amount = rate_for_month(plan, key)
            return {"label": f"{_MONTHS[month.month - 1]} {month.year}", "due_date": due,
                    "amount": amount, "items": [], "paid": 0.0, "balance": amount, "status": "due"}
        month = _shift_month(month, 1)
    return None


def effective_plan(plan: dict[str, Any] | None, today: date | None = None) -> dict[str, Any]:
    """The plan as it stands today.

    For a month-by-month plan the instalments and the total are what has been
    charged so far; any other plan is returned as stored.
    """
    plan = plan or {}
    if plan.get("payment_schedule") != MONTH_TO_MONTH:
        return plan
    rows = billed_months(plan, today)
    total = money(sum(r["amount"] for r in rows))
    return {**plan, "installments": rows, "net_payable": total, "agreed_total": total, "gross": total}


def build_fee_plan(
    components: list[dict[str, Any]],
    academic_year: str | None = None,
    agreed_total: float | None = None,
    discount: float = 0,
    discount_reason: str | None = None,
    start_on: Any = None,
    payment_schedule: str | None = None,
    monthly_amount: float | None = None,
) -> dict[str, Any]:
    """Build a student's fee plan.

    ``agreed_total`` is what the admin actually settled on with the parents and
    always wins. When it is omitted the plan falls back to
    ``class total - discount``. ``start_on`` is the admission date: a child who
    joins mid-year is scheduled from that date (see ``build_installments``).
    ``payment_schedule`` (see ``PAYMENT_SCHEDULES``) splits the total into the
    instalments the parents chose; it changes *when* money falls due, never how
    much.
    """
    if payment_schedule == MONTH_TO_MONTH:
        raise ValueError("Month-by-month plans are built with month_to_month_plan()")
    if payment_schedule is not None and payment_schedule not in PAYMENT_SCHEDULES:
        raise ValueError(f"Unknown payment schedule: {payment_schedule}")
    ay = academic_year or settings.academic_year
    items = [
        {
            "name": c.get("name", "Fee"),
            "amount": money(c.get("amount")),
            "frequency": c.get("frequency", "annual"),
        }
        for c in components
        if money(c.get("amount")) > 0
    ]
    installments = build_installments(items, ay, start_on)
    gross = money(sum(i["amount"] for i in installments))

    if agreed_total is not None:
        net = money(max(0.0, agreed_total))
    else:
        net = money(max(0.0, gross - money(discount)))

    if payment_schedule is not None and net > 0:
        installments = split_schedule(
            net, payment_schedule, ay, start_on,
            monthly_amount if payment_schedule == "monthly" else None,
        )
    else:
        installments = scale_installments(installments, gross, net, ay, start_on)

    return {
        "academic_year": ay,
        "items": items,
        "payment_schedule": payment_schedule,
        "monthly_amount": money(monthly_amount) if payment_schedule == "monthly" and monthly_amount else None,
        # Where the schedule starts (admission date, or a later agreed start).
        "schedule_start": as_date(start_on),
        "installments": installments,
        "gross": gross,
        "agreed_total": net,
        # Exactly one of these is non-zero: a concession off the standard fee,
        # or an agreed amount above it.
        "discount": money(max(0.0, gross - net)),
        "extra": money(max(0.0, net - gross)),
        "discount_reason": discount_reason,
        "net_payable": net,
        "generated_at": now_utc(),
    }


_KEEP = object()


def redate_plan(plan: dict[str, Any], start_on: Any, payment_schedule: Any = _KEEP) -> dict[str, Any]:
    """Re-lay an existing plan's schedule from the admission date.

    The total the parents agreed to (``net_payable``) is kept exactly; only
    when the instalments fall due changes. Used when an admission date is
    corrected, when the payment type changes, and to repair plans built before
    schedules honoured the admission date. The plan's payment type is kept
    unless a new one is given.
    """
    schedule = plan.get("payment_schedule") if payment_schedule is _KEEP else payment_schedule
    if schedule == MONTH_TO_MONTH:
        # Nothing to re-date in bulk: billing simply starts from the new date.
        return {**plan, "billing_start": as_date(start_on) or plan.get("billing_start")}
    return build_fee_plan(
        plan.get("items") or [],
        academic_year=plan.get("academic_year"),
        agreed_total=money(plan.get("net_payable", 0)),
        discount_reason=plan.get("discount_reason"),
        start_on=start_on,
        payment_schedule=schedule,
        # A fixed monthly amount belongs to the monthly type; it is kept on re-dating.
        monthly_amount=plan.get("monthly_amount") if schedule == "monthly" else None,
    )


def overdue_from(due_date: date, within_month: bool) -> date:
    """First day an unpaid instalment counts as overdue.

    Monthly payers settle a month's fee at any time during that month, so for
    them it becomes overdue on the 1st of the next month (December's fee on
    1 January). Other instalments are overdue the day after they fall due.
    """
    if within_month:
        return _shift_month(date(due_date.year, due_date.month, 1), 1)
    return due_date + timedelta(days=1)


def pays_within_month(plan: dict[str, Any] | None) -> bool:
    return (plan or {}).get("payment_schedule") in ("monthly", MONTH_TO_MONTH)


def allocate(
    installments: list[dict[str, Any]],
    amount_paid: float,
    today: date | None = None,
    within_month: bool = False,
) -> list[dict[str, Any]]:
    """Spread ``amount_paid`` across the schedule, earliest due date first."""
    today = today or date.today()
    left = money(amount_paid)
    rows = []

    for inst in installments:
        due_amount = money(inst.get("amount"))
        paid = money(min(left, due_amount))
        left = money(left - paid)
        balance = money(due_amount - paid)
        due_date = inst.get("due_date")
        if hasattr(due_date, "date"):  # datetime coming back from Mongo
            due_date = due_date.date()

        if balance <= 0.004:
            status = "paid"
        elif due_date and today >= overdue_from(due_date, within_month):
            status = "overdue"
        elif paid > 0:
            status = "partial"
        else:
            status = "due"

        rows.append(
            {
                "label": inst.get("label", ""),
                "due_date": due_date,
                "amount": due_amount,
                "items": inst.get("items", []),
                "paid": paid,
                "balance": balance,
                "status": status,
            }
        )
    return rows


def auto_allocate_items(
    installments: list[dict[str, Any]], already_paid: float, new_amount: float
) -> list[dict[str, Any]]:
    """Describe what a new payment is being collected *towards*."""
    rows = allocate(installments, already_paid)
    left = money(new_amount)
    items: list[dict[str, Any]] = []

    for row in rows:
        if left <= 0:
            break
        if row["balance"] <= 0:
            continue
        take = money(min(left, row["balance"]))
        left = money(left - take)
        names = ", ".join(dict.fromkeys(i.get("name", "Fee") for i in row["items"]))
        label = f"{row['label']} - {names}" if names else row["label"]
        items.append({"name": label[:120], "amount": take})

    if left > 0:
        items.append({"name": "Advance / Other", "amount": left})
    return items


def as_date(value: Any) -> date | None:
    if hasattr(value, "date"):  # datetime coming back from Mongo
        return value.date()
    return value if isinstance(value, date) else None


def apply_next_due_override(
    rows: list[dict[str, Any]], override: Any, today: date | None = None
) -> list[dict[str, Any]]:
    """Move the next unpaid instalment to a date the admin agreed at the desk.

    The date is not cosmetic: it decides whether the child counts as overdue,
    so the row's status is recomputed from it. Rows that are already settled,
    and later instalments, are left on the automatic schedule.
    """
    due_on = as_date(override)
    if due_on is None:
        return rows

    today = today or date.today()
    for row in rows:
        if row["balance"] <= 0.004:
            continue
        row["due_date"] = due_on
        if due_on < today:
            row["status"] = "overdue"
        else:
            row["status"] = "partial" if row["paid"] > 0 else "due"
        break
    return rows


def summarise(
    fee_plan: dict[str, Any] | None,
    total_paid: float,
    next_due_override: Any = None,
) -> dict[str, Any]:
    """Ledger totals for a student."""
    plan = effective_plan(fee_plan)
    installments = plan.get("installments", [])
    net = money(plan.get("net_payable", 0))
    paid = money(total_paid)
    rows = apply_next_due_override(
        allocate(installments, paid, within_month=pays_within_month(plan)), next_due_override
    )
    next_due = next((r for r in rows if r["balance"] > 0), None)
    if next_due is None and plan.get("payment_schedule") == MONTH_TO_MONTH:
        # Everything charged is settled: show the coming month, which is not owed yet.
        upcoming = next_month_preview(plan)
        credit = money(max(0.0, paid - net))
        if upcoming and credit < upcoming["amount"]:
            next_due = {**upcoming, "paid": credit, "balance": money(upcoming["amount"] - credit)}

    return {
        "academic_year": plan.get("academic_year", settings.academic_year),
        "gross": money(plan.get("gross", 0)),
        "discount": money(plan.get("discount", 0)),
        "extra": money(plan.get("extra", 0)),
        "net_payable": net,
        "total_paid": paid,
        "balance": money(net - paid),
        "installments": rows,
        "next_due": next_due,
        "overdue_amount": money(sum(r["balance"] for r in rows if r["status"] == "overdue")),
    }
