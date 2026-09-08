"""One-time recording of confirmed historical salary payments, never auto-pay future months."""
from datetime import date
from hashlib import sha256

from bson import ObjectId

from .finance import academic_period, as_date, payroll_people, salary_allowances
from ..utils import money, now_utc, serialize, to_object_id


async def salary_history_plan(db, through: date):
    start, end = academic_period()
    if not start <= through <= min(date.today(), end):
        raise ValueError('The confirmed cutoff must be within the current academic year and not in the future')
    recorded = [serialize(r) for r in await db.expenses.find({}).to_list(None)]
    people = await payroll_people(db)
    existing = []
    for row in recorded:
        if row.get('cancelled') or row.get('category') != 'salary' or row.get('status', 'paid') != 'planned':
            continue
        month = date.fromisoformat(row['salary_month'] + '-01')
        if start <= month <= through and as_date(row['paid_on']) <= through:
            existing.append(row)
    allowances = salary_allowances(people, recorded, start, through)
    recorded_ids = {r['id'] for r in recorded}
    inserts = []
    for row in allowances:
        # A cancelled or edited imported record must never be silently recreated.
        key = f'confirmed-salary-history:{row["employee_key"]}:{row["salary_month"]}'
        oid = ObjectId(sha256(key.encode()).hexdigest()[:24])
        if str(oid) in recorded_ids:
            continue
        inserts.append({**row, 'history_key': key, '_id': oid})
    advances = await db.salary_advances.find({'cancelled': {'$ne': True}}).to_list(None)
    for row in existing + inserts:
        if any(a['employee_key'] == row.get('employee_key') and a['schedule'][0]['month'] <= row['salary_month'] for a in advances):
            raise ValueError('This salary history overlaps an advance recovery period. Record those salary payments through Expenses to apply deductions.')
    return {'existing': existing, 'inserts': inserts, 'through': through}


def describe_plan(plan):
    months = {}
    for row in plan['existing'] + plan['inserts']:
        month = row['salary_month']
        amounts = months.setdefault(month, {'entries': 0, 'amount': 0})
        amounts['entries'] += 1
        amounts['amount'] = money(amounts['amount'] + row['amount'])
    return {'through': str(plan['through']), 'months': months,
            'entries_to_create': len(plan['inserts']), 'entries_to_mark_paid': len(plan['existing']),
            'total_to_mark_paid': money(sum(m['amount'] for m in months.values()))}


async def apply_salary_history(db, plan, actor):
    created = updated = 0
    for row in plan['existing']:
        result = await db.expenses.update_one(
            {'_id': to_object_id(row['id']), 'status': 'planned', 'cancelled': {'$ne': True}, 'amount': row['amount']},
            {'$set': {'status': 'paid', 'updated_at': now_utc(), 'updated_by': actor,
                      'history_confirmed_through': str(plan['through'])}})
        updated += result.modified_count
    for row in plan['inserts']:
        doc = {k: v for k, v in row.items() if k not in ('id', 'automatic')}
        doc.update(status='paid', created_at=now_utc(), created_by=actor,
                   history_confirmed_through=str(plan['through']),
                   notes='Historical salary payment confirmed by the school. Ledger date uses the scheduled month/start date; update if the actual payment date differs.')
        result = await db.expenses.update_one({'_id': row['_id']}, {'$setOnInsert': doc}, upsert=True)
        created += result.upserted_id is not None
    return {'created': created, 'updated': updated}
