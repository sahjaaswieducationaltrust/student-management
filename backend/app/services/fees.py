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

from datetime import date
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

PAYMENT_SCHEDULE_LABELS: dict[str, str] = {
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
) -> list[dict[str, Any]]:
    """Split the agreed total into the instalments the parents chose.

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
    rows = []
    for n in range(count):
        offset = (n * span) // count
        due = first_due if n == 0 else _shift_month(first_month, offset)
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


def build_fee_plan(
    components: list[dict[str, Any]],
    academic_year: str | None = None,
    agreed_total: float | None = None,
    discount: float = 0,
    discount_reason: str | None = None,
    start_on: Any = None,
    payment_schedule: str | None = None,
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
        installments = split_schedule(net, payment_schedule, ay, start_on)
    else:
        installments = scale_installments(installments, gross, net, ay, start_on)

    return {
        "academic_year": ay,
        "items": items,
        "payment_schedule": payment_schedule,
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
    return build_fee_plan(
        plan.get("items") or [],
        academic_year=plan.get("academic_year"),
        agreed_total=money(plan.get("net_payable", 0)),
        discount_reason=plan.get("discount_reason"),
        start_on=start_on,
        payment_schedule=schedule,
    )


def allocate(
    installments: list[dict[str, Any]], amount_paid: float, today: date | None = None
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
        elif due_date and due_date < today:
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
    plan = fee_plan or {}
    installments = plan.get("installments", [])
    net = money(plan.get("net_payable", 0))
    paid = money(total_paid)
    rows = apply_next_due_override(allocate(installments, paid), next_due_override)
    next_due = next((r for r in rows if r["balance"] > 0), None)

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
