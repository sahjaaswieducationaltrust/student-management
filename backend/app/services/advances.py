"""Salary advance schedules and deductions. Only posted salary payments recover money."""
from decimal import Decimal, ROUND_HALF_UP

from fastapi import HTTPException
from pymongo.errors import OperationFailure

from ..utils import money, serialize, to_object_id


def cents(amount):
    return int((Decimal(str(amount)) * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def next_month(month):
    year, number = map(int, month.split('-'))
    return f'{year + (number == 12):04d}-{number % 12 + 1:02d}'


DEFAULT_RECOVERY_MONTHS = 5


def spread(total_cents, first_month, months=DEFAULT_RECOVERY_MONTHS):
    """Equal monthly parts from ``first_month``; the last absorbs rounding."""
    months = max(1, int(months))
    remaining = int(total_cents)
    installment = int((Decimal(remaining) / months).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    month, rows = first_month, []
    for index in range(months):
        part = remaining if index == months - 1 else min(installment, remaining)
        rows.append({'month': month, 'amount': part / 100})
        remaining -= part
        month = next_month(month)
    return rows


def recovery_schedule(amount, issued_on, months=DEFAULT_RECOVERY_MONTHS):
    """Equal share of the advance each month (20% over the default five), from next month."""
    return spread(cents(amount), next_month(str(issued_on)[:7]), months)


def spread_fixed(total_cents, first_month, per_month):
    """``per_month`` each month from ``first_month``; the last month takes what is left."""
    step, remaining = cents(per_month), int(total_cents)
    month, rows = first_month, []
    while remaining > 0:
        part = min(step, remaining)
        rows.append({'month': month, 'amount': part / 100})
        remaining -= part
        month = next_month(month)
    return rows


def respread_schedule(schedule, new_total, first_month, months=None, recovered_cents=0, per_month=None):
    """New recovery plan: history as actually recovered, the rest from ``first_month``.

    Months before ``first_month`` keep only what was really taken from salary
    (oldest instalments first), so recovery history is never rewritten. All
    that is still owed - including any instalment that was missed - is spread
    from ``first_month``: ``per_month`` each month, or in ``months`` equal parts.
    """
    kept, left = [], int(recovered_cents)
    for row in schedule:
        if row['month'] >= first_month or left <= 0:
            continue
        take = min(cents(row['amount']), left)
        kept.append({'month': row['month'], 'amount': take / 100})
        left -= take
    rest = cents(new_total) - sum(cents(r['amount']) for r in kept)
    if rest <= 0:
        return kept
    if per_month:
        return kept + spread_fixed(rest, first_month, per_month)
    return kept + spread(rest, first_month, months or DEFAULT_RECOVERY_MONTHS)


def salary_recorded_from(entries, employee_key, name, first_month):
    """True when a paid salary for this employee already exists from ``first_month`` on."""
    return any(
        e.get('status', 'paid') == 'paid' and not e.get('cancelled')
        and (e.get('employee_key') == employee_key
             or (not e.get('employee_key') and e.get('payee', '').casefold() == name.casefold()))
        and e.get('salary_month', '') >= first_month
        for e in entries)


def recovery_totals(expenses):
    totals = {}
    for row in expenses:
        if row.get('cancelled') or row.get('status', 'paid') != 'paid':
            continue
        for deduction in row.get('advance_recoveries', []):
            key = deduction['advance_id']
            totals[key] = totals.get(key, 0) + cents(deduction['amount'])
    return totals


def calculate_recoveries(advances, recovered, employee_key, salary_month, gross):
    available = cents(gross)
    deductions = []
    for advance in sorted(advances, key=lambda a: (str(a['issued_on']), str(a['id']))):
        if advance.get('cancelled') or advance['employee_key'] != employee_key:
            continue
        aid = advance['id']
        due = sum(cents(r['amount']) for r in advance['schedule'] if r['month'] <= salary_month)
        amount = min(available, max(0, due - recovered.get(aid, 0)),
                     max(0, cents(advance['amount']) - recovered.get(aid, 0)))
        if amount > 0:
            deductions.append({'advance_id': aid, 'amount': amount / 100})
            available -= amount
    return deductions


def describe_advance(advance, expenses):
    total = recovery_totals(expenses).get(advance['id'], 0)
    remaining_recovered = total
    schedule = []
    # Apply actual recovery oldest installment first, even when a salary was paid late.
    for row in advance['schedule']:
        applied = min(cents(row['amount']), remaining_recovered)
        remaining_recovered -= applied
        schedule.append({**row, 'recovered': applied / 100, 'remaining': (cents(row['amount']) - applied) / 100})
    return {**advance, 'schedule': schedule, 'recovered': total / 100,
            'outstanding': max(0, cents(advance['amount']) - total) / 100,
            'status': 'cancelled' if advance.get('cancelled') else 'repaid' if total >= cents(advance['amount']) else 'recovering'}


async def load_advances(db, session=None):
    return [serialize(r) for r in await db.salary_advances.find({}, session=session).to_list(None)]


async def payroll_transaction(db, callback):
    try:
        async with db.client.start_session() as session:
            return await session.with_transaction(callback)
    except OperationFailure as error:
        if error.code == 20:
            raise HTTPException(503, 'Salary advance deductions require MongoDB Atlas or a replica set with transactions.') from error
        raise


async def lock_employee(db, employee_key, session):
    kind, employee_id = employee_key.split(':')
    person = await db['teachers' if kind == 'teacher' else 'staff'].find_one_and_update(
        {'_id': to_object_id(employee_id)}, {'$inc': {'payroll_revision': 1}},
        return_document=True, session=session)
    if not person:
        raise HTTPException(422, 'Employee not found')
    return person


async def salary_deductions(db, employee_key, month, gross, session=None, exclude_id=None):
    expenses = [serialize(r) for r in await db.expenses.find({}, session=session).to_list(None)
                if str(r['_id']) != str(exclude_id)]
    advances = await load_advances(db, session)
    return calculate_recoveries(advances, recovery_totals(expenses), employee_key, month, gross)


async def prepare_salary(db, doc, session=None, exclude_id=None):
    if doc['category'] != 'salary' or not doc.get('employee_key'):
        return doc
    if doc.get('status', 'paid') == 'paid' and doc['salary_month'] > str(doc['paid_on'])[:7]:
        raise HTTPException(422, 'Use Salary Advances for money paid before the salary month.')
    recoveries = await salary_deductions(db, doc['employee_key'], doc['salary_month'], doc['amount'], session, exclude_id)
    deducted = money(sum(r['amount'] for r in recoveries))
    # Planned entries preview deductions but never recover an advance.
    return {**doc, 'advance_recoveries': recoveries if doc.get('status', 'paid') == 'paid' else [],
            'advance_deduction': deducted, 'net_paid': money(doc['amount'] - deducted)}
