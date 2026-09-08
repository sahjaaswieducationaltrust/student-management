"""Academic finance period and salary allowances derived from the saved payroll."""
from calendar import monthrange
from datetime import date, datetime

from ..config import settings
from ..utils import money, person_name, encode_dates


def academic_period():
    year = int(settings.academic_year.split('-')[0])
    return date(year, 6, 1), date(year + 1, 4, 30)


def income_query(start, end):
    from .payments import day_start, day_end
    window = {'paid_on': {'$gte': day_start(start), '$lte': day_end(end)}}
    if (start, end) == academic_period():
        # Advance receipts collected before June still belong to this school year.
        return {'$or': [{'academic_year': settings.academic_year},
                        {'academic_year': None, **window}]}
    return window


def as_date(value):
    if isinstance(value, datetime):
        return value.date()
    return date.fromisoformat(value[:10]) if isinstance(value, str) else value


async def active_fee_students(db):
    return await db.students.find({'status': 'active'}, {'fee_plan.net_payable': 1}).to_list(None)


def agreed_fee_total(students):
    # The dashboard and finance forecast must use the same negotiated net fees.
    return money(sum(money((s.get('fee_plan') or {}).get('net_payable', 0)) for s in students))


async def payroll_people(db):
    people = []
    for collection, kind in [('teachers', 'teacher'), ('staff', 'staff')]:
        for person in await db[collection].find({'status': 'active'}).to_list(None):
            people.append({
                'employee_key': f'{kind}:{person["_id"]}',
                'payee': person_name(person.get('first_name'), person.get('last_name')),
                'employee_no': person.get('employee_no', ''), 'kind': kind,
                'salary': money(person.get('salary')), 'date_of_joining': person.get('date_of_joining'),
            })
    return people


def salary_allowances(people, recorded, start, end):
    """Remaining monthly allowance after linked paid/planned entries, including partial payments.

    Existing name-only entries are reconciled only when the payroll name is unique.
    Current salaries are estimates, not claims that a historical payment occurred.
    """
    year_start, year_end = academic_period()
    names = {}
    for person in people:
        names.setdefault(person['payee'].strip().casefold(), []).append(person['employee_key'])
    covered = {}
    for entry in recorded:
        if entry.get('cancelled') or entry.get('category') != 'salary':
            continue
        key = entry.get('employee_key')
        if not key:
            candidates = names.get(entry.get('payee', '').strip().casefold(), [])
            key = candidates[0] if len(candidates) == 1 else None
        if key:
            pair = (key, entry.get('salary_month'))
            covered[pair] = money(covered.get(pair, 0) + entry['amount'])
    rows = []
    month = year_start
    while month <= year_end:
        month_end = date(month.year, month.month, monthrange(month.year, month.month)[1])
        for person in people:
            joined = as_date(person.get('date_of_joining')) or year_start
            if joined > month_end or person['salary'] <= 0:
                continue
            expense_date = max(month, joined)
            if not start <= expense_date <= end:
                continue
            salary_month = month.strftime('%Y-%m')
            remaining = money(max(0, person['salary'] - covered.get((person['employee_key'], salary_month), 0)))
            if remaining <= 0:
                continue
            rows.append({
                'id': f'salary:{person["employee_key"]}:{salary_month}',
                'employee_key': person['employee_key'], 'description': f'{salary_month} salary',
                'category': 'salary', 'amount': remaining, 'paid_on': encode_dates(expense_date),
                'salary_month': salary_month, 'payee': person['payee'], 'status': 'planned',
                'mode': 'bank_transfer', 'reference': '', 'cancelled': False, 'automatic': True,
                'notes': 'Allowance from current saved salary; not yet recorded as paid.',
            })
        month = date(month.year + (month.month == 12), month.month % 12 + 1, 1)
    return rows


async def expense_rows(db, start, end):
    from ..utils import serialize
    recorded = [serialize(r) for r in await db.expenses.find({}).to_list(None)]
    people = await payroll_people(db)
    scheduled = salary_allowances(people, recorded, start, end)
    return [r for r in recorded if start <= as_date(r['paid_on']) <= end] + scheduled
