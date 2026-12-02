"""Offline API checks using an in-memory ledger; never connects to MongoDB."""
import sys
import unittest
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bson import ObjectId
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.config import settings
from app.db import get_db
from app.deps import get_current_user
from app.routers.expenses import router
from app.routers.income import router as income_router
from app.services.payments import day_start
from app.services.salary_history import salary_history_plan, apply_salary_history, describe_plan
import asyncio

# These tests cover manual salary entry; automatic posting has its own tests
# (test_salary_autopay.py) and would otherwise add entries behind their backs.
settings.salary_autopay_from = ''


def matches(doc, query):
    for key, expected in query.items():
        if key == '$or':
            if not any(matches(doc, item) for item in expected):
                return False
            continue
        value = doc.get(key)
        if isinstance(expected, dict):
            for op, target in expected.items():
                if op == '$ne' and value == target:
                    return False
                if op == '$gte' and value < target:
                    return False
                if op == '$lte' and value > target:
                    return False
        elif value != expected:
            return False
    return True


class Cursor:
    def __init__(self, rows):
        self.rows = deepcopy(rows)

    def sort(self, keys, direction=None):
        if isinstance(keys, str):
            keys = [(keys, direction)]
        for key, direction in reversed(keys):
            self.rows.sort(key=lambda r: r[key], reverse=direction < 0)
        return self

    def skip(self, count):
        self.rows = self.rows[count:]
        return self

    def limit(self, count):
        self.rows = self.rows[:count]
        return self

    async def to_list(self, length):
        return self.rows if length is None else self.rows[:length]


class Collection:
    def __init__(self):
        self.rows = []

    async def insert_one(self, doc, **kwargs):
        doc['_id'] = ObjectId()
        self.rows.append(deepcopy(doc))
        return SimpleNamespace(inserted_id=doc['_id'])

    def find(self, query, *args, **kwargs):
        return Cursor([r for r in self.rows if matches(r, query)])

    async def find_one(self, query, **kwargs):
        return next((deepcopy(r) for r in self.rows if matches(r, query)), None)

    async def count_documents(self, query):
        return sum(matches(r, query) for r in self.rows)

    async def update_one(self, query, update, upsert=False, **kwargs):
        row = next((r for r in self.rows if matches(r, query)), None)
        if row is not None:
            row.update(deepcopy(update.get('$set', {})))
            return SimpleNamespace(modified_count=bool(update.get('$set')), upserted_id=None)
        if upsert:
            doc = {**query, **deepcopy(update.get('$setOnInsert', {}))}
            self.rows.append(doc)
            return SimpleNamespace(modified_count=0, upserted_id=doc['_id'])
        return SimpleNamespace(modified_count=0, upserted_id=None)

    async def find_one_and_update(self, query, update, **kwargs):
        for row in self.rows:
            if matches(row, query):
                row.update(deepcopy(update.get('$set', {})))
                for key, value in update.get('$inc', {}).items():
                    row[key] = row.get(key, 0) + value
                for key, value in update.get('$push', {}).items():
                    row.setdefault(key, []).append(deepcopy(value))
                return deepcopy(row)

    async def aggregate(self, pipeline):
        rows = [r for r in self.rows if matches(r, pipeline[0]['$match'])]
        key = pipeline[1]['$group']['_id']
        totals = {}
        for row in rows:
            group = row['paid_on'].strftime('%Y-%m') if isinstance(key, dict) else row[key[1:]]
            totals[group] = totals.get(group, 0) + row['amount']
        return Cursor([{'_id': k, 'amount': v} for k, v in sorted(totals.items())])


class Database(SimpleNamespace):
    def __getitem__(self, name):
        return getattr(self, name)

    @property
    def client(self):
        return self

    def start_session(self):
        database = self
        class Session:
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                pass
            async def with_transaction(self, callback):
                backup = {k: deepcopy(v.rows) for k, v in vars(database).items() if isinstance(v, Collection)}
                try:
                    return await callback(self)
                except Exception:
                    for key, rows in backup.items():
                        getattr(database, key).rows = rows
                    raise
        return Session()


class ExpenseTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(expenses=Collection(), payments=Collection(), teachers=Collection(), staff=Collection(), students=Collection(), additional_income=Collection(), salary_advances=Collection())
        self.db.students.rows = [dict(_id=ObjectId(), status='active', fee_plan={'net_payable': 20000})]
        self.user = {'id': 'test-user', 'role': 'admin'}
        app = FastAPI()
        app.include_router(router)
        app.include_router(income_router)
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[get_current_user] = lambda: self.user
        self.client = TestClient(app)
        self.payload = dict(description='Teacher salary', category='salary', amount='12500.25',
                            paid_on='2026-06-30', salary_month='2026-06', payee='Meera', mode='bank_transfer')

    def create(self, **changes):
        response = self.client.post('/api/expenses', json={**self.payload, **changes})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def summary(self, **params):
        response = self.client.get('/api/expenses/summary', params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_create_edit_cancel_and_totals(self):
        self.db.payments.rows = [dict(amount=20000, paid_on=day_start(date(2026, 6, 1))),
                                 dict(amount=999, paid_on=day_start(date(2026, 6, 1)), cancelled=True)]
        salary = self.create()
        self.create(category='purchase', amount='499.75', description='Books')
        result = self.summary()
        self.assertEqual((result['total_income'], result['total_expenses'], result['net_profit']), (20000, 13000, 7000))
        response = self.client.put('/api/expenses/' + salary['id'], json={**self.payload, 'amount': '13000.25'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.summary()['total_expenses'], 13500)
        response = self.client.post('/api/expenses/' + salary['id'] + '/cancel', json={'reason': 'Duplicate payment'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.summary()['total_expenses'], 499.75)
        self.assertEqual(self.client.get('/api/expenses').json()['total'], 1)
        self.assertEqual(self.client.get('/api/expenses?include_cancelled=true').json()['total'], 2)
        self.assertEqual(self.client.put('/api/expenses/' + salary['id'], json=self.payload).status_code, 404)

    def test_franchise_expenses_and_kit_settlement(self):
        kit = self.create(category='student_kit', description='Uniforms and books',
                          payee='Franchise', amount='5000', status='planned')
        self.create(category='franchise_marketing', description='Marketing fee',
                    payee='Franchise', amount='1000')
        result = self.summary()
        self.assertEqual((result['planned_expenses'], result['paid_expenses'], result['net_profit']), (5000, 1000, 14000))
        self.assertEqual({r['key']: r['amount'] for r in result['by_category']},
                         {'student_kit': 5000, 'franchise_marketing': 1000})
        for category in ['student_kit', 'franchise_marketing']:
            response = self.client.get('/api/expenses', params={'category': category})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['total'], 1)
            self.assertEqual(response.json()['items'][0]['category'], category)
        response = self.client.put('/api/expenses/' + kit['id'], json={**kit, 'status': 'paid'})
        self.assertEqual(response.status_code, 200, response.text)
        result = self.summary()
        self.assertEqual((result['planned_expenses'], result['paid_expenses'], result['total_expenses']), (0, 6000, 6000))

    def test_rent_month_keeps_late_payment_in_academic_year(self):
        self.create(category='rent', amount='1000', status='planned', rent_month='2027-04', paid_on='2027-05-08')
        may = self.create(category='rent', amount='2000', status='planned', rent_month='2027-05', paid_on='2027-06-07')
        self.create(category='rent', amount='3000', status='planned', rent_month='2027-06', paid_on='2027-06-07')
        result = self.summary()
        self.assertEqual(result['year_to'], '2027-05-31')
        self.assertEqual(result['total_expenses'], 3000)
        self.assertEqual({r['month']: r['expenses'] for r in result['by_month']}, {'2027-04': 1000, '2027-05': 2000})
        rows = self.client.get('/api/expenses', params={'date_from': '2027-05-01', 'date_to': '2027-05-31'}).json()['items']
        self.assertEqual([r['id'] for r in rows], [may['id']])
        self.create(category='rent', amount='500', status='planned', paid_on='2027-05-15')
        self.assertEqual(self.summary()['total_expenses'], 3500)

    def test_period_boundaries_and_expense_only_month(self):
        self.db.students.rows = []
        self.create()
        self.create(paid_on='2026-07-01', salary_month='2026-07', amount='100')
        january = self.summary(date_from='2026-06-01', date_to='2026-06-30')
        self.assertEqual(january['period_expenses'], 12500.25)
        self.assertEqual(january['total_expenses'], 12600.25)
        self.assertEqual(january['net_profit'], -12600.25)
        self.assertEqual([m['month'] for m in self.summary()['by_month']], ['2026-06', '2026-07'])
        self.assertEqual(self.summary(date_from='2024-01-01', date_to='2024-12-31')['period_expenses'], 0)
        for path in ['/api/expenses', '/api/expenses/summary']:
            self.assertEqual(self.client.get(path + '?date_from=2025-02-01&date_to=2025-01-01').status_code, 422)

    def test_period_category_totals_include_planned_exclude_cancelled(self):
        self.create(category='function', amount='100')
        self.create(category='rent', amount='200', status='planned')
        self.create(category='rent', amount='900', paid_on='2026-07-01')
        cancelled = self.create(category='function', amount='50')
        self.client.post('/api/expenses/' + cancelled['id'] + '/cancel', json={'reason': 'Duplicate'})
        result = self.summary(date_from='2026-06-01', date_to='2026-06-30')
        self.assertEqual({r['key']: r['amount'] for r in result['period_by_category']},
                         {'function': 100, 'rent': 200})
        self.assertEqual(sum(r['amount'] for r in result['period_by_category']), result['period_expenses'])
        self.assertEqual(sum(r['amount'] for r in result['by_category']), result['total_expenses'])
        self.assertEqual(result['total_expenses'], 1200)

    def test_validation(self):
        for changes in [{'amount': '0'}, {'amount': '-1'}, {'amount': 'NaN'}, {'amount': '1.001'},
                        {'description': '  '}, {'payee': ' '}, {'salary_month': None},
                        {'salary_month': '2025-13'}, {'category': 'unknown'},
                        {'paid_on': str(date.today() + timedelta(days=1))}]:
            with self.subTest(changes=changes):
                self.assertEqual(self.client.post('/api/expenses', json={**self.payload, **changes}).status_code, 422)

    def test_roles_and_pagination(self):
        expense = self.create()
        self.create(category='activity')
        self.assertEqual(len(self.client.get('/api/expenses?page_size=1').json()['items']), 1)
        self.assertEqual(self.client.get('/api/expenses?category=salary').json()['total'], 1)
        self.user['role'] = 'teacher'
        self.assertEqual(self.client.post('/api/expenses', json=self.payload).status_code, 403)
        self.assertEqual(self.client.put('/api/expenses/' + expense['id'], json=self.payload).status_code, 403)
        self.user['role'] = 'staff'
        self.create()
        self.assertEqual(self.client.post('/api/expenses/' + expense['id'] + '/cancel', json={'reason': 'Duplicate'}).status_code, 403)

    def test_full_year_includes_advance_receipts_for_same_year(self):
        self.db.payments.rows = [
            dict(amount=85000, academic_year='2026-27', paid_on=day_start(date(2026, 4, 1))),
            dict(amount=111000, academic_year='2026-27', paid_on=day_start(date(2026, 9, 1))),
            dict(amount=100, academic_year='2025-26', paid_on=day_start(date(2026, 7, 1))),
        ]
        self.assertEqual(self.summary()['fees_collected'], 196000)
        september = self.summary(date_from='2026-09-01', date_to='2026-09-30')
        self.assertEqual(september['by_month'][0]['collected'], 111000)
        self.assertEqual(september['total_income'], 20000)

    def test_payroll_schedule_and_partial_payments(self):
        teacher_id, staff_id = ObjectId(), ObjectId()
        self.db.teachers.rows = [dict(_id=teacher_id, first_name='Meera', salary=10000, status='active')]
        self.db.staff.rows = [dict(_id=staff_id, first_name='Helper', salary=5000, status='active', date_of_joining=day_start(date(2026, 7, 15)))]
        self.assertEqual(self.summary()['total_expenses'], 12 * 10000 + 11 * 5000)
        self.assertEqual(self.summary()['planned_expenses'], 175000)
        self.assertEqual(self.summary()['paid_expenses'], 0)
        rows = self.client.get('/api/expenses?page_size=200').json()['items']
        self.assertEqual(len(rows), 23)
        self.assertEqual(len([r for r in rows if r['salary_month'] == '2026-06']), 1)
        payment = self.create(amount='4000', employee_key=f'teacher:{teacher_id}')
        self.assertEqual(self.summary()['total_expenses'], 175000)
        self.assertEqual(self.summary()['planned_expenses'], 171000)
        self.assertEqual(self.summary()['paid_expenses'], 4000)
        self.client.post('/api/expenses/' + payment['id'] + '/cancel', json={'reason': 'Incorrect'})
        self.assertEqual(self.summary()['planned_expenses'], 175000)
        # Legacy name-only payments also replace the unique matching employee allowance.
        self.create(amount='10000')
        self.assertEqual(self.summary()['total_expenses'], 175000)
        self.assertEqual(self.summary()['planned_expenses'], 165000)

    def test_future_planned_cost(self):
        self.create(category='function', status='planned', paid_on='2027-04-10', amount='500')
        self.assertEqual(self.summary()['planned_expenses'], 500)
        self.assertEqual(self.summary()['paid_expenses'], 0)

    def test_agreed_income_includes_daycare_once_and_ignores_collections(self):
        self.db.students.rows = [
            dict(status='active', fee_plan={'net_payable': 65000, 'gross': 70000, 'components': [{'name': 'Daycare', 'amount': 15000}]}),
            dict(status='active', fee_plan={'net_payable': 40000}),
            dict(status='inactive', fee_plan={'net_payable': 90000}),
            dict(status='active', fee_plan=None),
        ]
        self.db.payments.rows = [dict(amount=30000, academic_year='2026-27', paid_on=day_start(date(2026, 9, 1)))]
        summary = self.summary()
        self.assertEqual(summary['agreed_fee_income'], 105000)
        self.assertEqual(summary['total_income'], 105000)
        self.assertEqual(summary['fees_collected'], 30000)
        self.db.payments.rows[0]['amount'] = 40000
        self.assertEqual(self.summary()['total_income'], 105000)
        # Daily filters do not substitute one day's expenses into the annual forecast.
        self.create(category='purchase', amount='500')
        daily = self.summary(date_from='2026-09-01', date_to='2026-09-01')
        self.assertEqual(daily['total_expenses'], 500)
        self.assertEqual(daily['period_expenses'], 0)
        self.assertEqual(daily['net_profit'], 104500)

    def extra_income(self, **changes):
        payload = dict(description='Karate classes', category='karate', amount='2500', paid_on='2026-07-01',
                       payer='Student group', academic_year='2026-27', status='expected', mode='cash')
        return {**payload, **changes}

    def test_extra_income_create_edit_receive_cancel(self):
        response = self.client.post('/api/income', json=self.extra_income())
        self.assertEqual(response.status_code, 201, response.text)
        entry = response.json()
        self.assertEqual(self.summary()['total_income'], 22500)
        self.assertEqual(self.client.get('/api/income').json()['expected'], 2500)
        response = self.client.put('/api/income/' + entry['id'], json=self.extra_income(amount='3000', status='received'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.summary()['total_income'], 23000)
        self.assertEqual(self.client.get('/api/income').json()['received'], 3000)
        # Another academic year's income must not enter this forecast.
        self.client.post('/api/income', json=self.extra_income(academic_year='2025-26', paid_on='2025-07-01'))
        self.assertEqual(self.summary()['additional_income'], 3000)
        self.assertEqual(self.client.get('/api/income?date_from=2026-08-01').json()['total_amount'], 0)
        response = self.client.post('/api/income/' + entry['id'] + '/cancel', json={'reason': 'Duplicate'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.summary()['total_income'], 20000)
        self.assertEqual(self.client.get('/api/income').json()['total'], 0)
        self.assertEqual(self.client.get('/api/income?include_cancelled=true').json()['total'], 1)
        self.assertEqual(self.client.put('/api/income/' + entry['id'], json=self.extra_income()).status_code, 404)

    def test_extra_income_validation_roles_and_backdates(self):
        for changes in [{'amount': '-1'}, {'amount': 'NaN'}, {'amount': '0.001'}, {'category': 'unknown'},
                        {'payer': ' '}, {'description': ' '}, {'academic_year': '2026-29'},
                        {'status': 'received', 'paid_on': str(date.today() + timedelta(days=1))}]:
            with self.subTest(changes=changes):
                self.assertEqual(self.client.post('/api/income', json=self.extra_income(**changes)).status_code, 422)
        future = self.client.post('/api/income', json=self.extra_income(status='expected', paid_on='2027-04-01'))
        self.assertEqual(future.status_code, 201)
        self.user['role'] = 'teacher'
        self.assertEqual(self.client.post('/api/income', json=self.extra_income()).status_code, 403)
        self.assertEqual(self.client.put('/api/income/' + future.json()['id'], json=self.extra_income()).status_code, 403)
        self.user['role'] = 'staff'
        self.assertEqual(self.client.post('/api/income', json=self.extra_income(paid_on='2026-06-01')).status_code, 201)
        self.assertEqual(self.client.post('/api/income/' + future.json()['id'] + '/cancel', json={'reason': 'Duplicate'}).status_code, 403)
        self.create(category='other', paid_on='2025-12-10', amount='25')
        self.assertEqual(self.summary(date_from='2025-12-10', date_to='2025-12-10')['period_expenses'], 25)

    def test_all_agreements_without_student_limit(self):
        self.db.students.rows = [dict(status='active', fee_plan={'net_payable': 100}) for _ in range(5001)]
        self.assertEqual(self.summary()['agreed_fee_income'], 500100)

    def test_confirmed_history_is_paid_once_and_future_remains_planned(self):
        teacher_id = ObjectId()
        self.db.teachers.rows = [dict(_id=teacher_id, first_name='Meera', salary=10000, status='active')]
        self.create(amount='4000', employee_key=f'teacher:{teacher_id}')
        before = self.summary()
        plan = asyncio.run(salary_history_plan(self.db, date(2026, 8, 31)))
        self.assertEqual(describe_plan(plan)['total_to_mark_paid'], 26000)
        self.assertEqual(describe_plan(plan)['entries_to_create'], 3)
        result = asyncio.run(apply_salary_history(self.db, plan, 'test-confirmation'))
        self.assertEqual(result, {'created': 3, 'updated': 0})
        after = self.summary()
        self.assertEqual(after['total_expenses'], before['total_expenses'])
        self.assertEqual(after['paid_expenses'], 30000)
        self.assertEqual(after['planned_expenses'], 90000)
        again = asyncio.run(salary_history_plan(self.db, date(2026, 8, 31)))
        self.assertEqual(describe_plan(again)['total_to_mark_paid'], 0)
        self.assertEqual(asyncio.run(apply_salary_history(self.db, plan, 'test-confirmation'))['created'], 0)
        imported = next(r for r in self.db.expenses.rows if r.get('history_key'))
        imported['cancelled'] = True
        self.assertEqual(describe_plan(asyncio.run(salary_history_plan(self.db, date(2026, 8, 31))))['total_to_mark_paid'], 0)

    def test_history_updates_existing_planned_salary_and_rejects_future_cutoff(self):
        self.create(status='planned', amount='500')
        plan = asyncio.run(salary_history_plan(self.db, date(2026, 8, 31)))
        self.assertEqual(describe_plan(plan)['entries_to_mark_paid'], 1)
        asyncio.run(apply_salary_history(self.db, plan, 'test-confirmation'))
        self.assertEqual(self.summary()['paid_expenses'], 500)
        with self.assertRaises(ValueError):
            asyncio.run(salary_history_plan(self.db, date.today() + timedelta(days=1)))


if __name__ == '__main__':
    unittest.main()
