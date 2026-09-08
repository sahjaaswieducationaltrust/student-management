"""Offline salary advance workflow tests; never writes to the school's database."""
import sys
import unittest
from datetime import date
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bson import ObjectId
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.db import get_db
from app.deps import get_current_user
from app.routers.advances import router as advances_router
from app.routers.expenses import router as expenses_router
from app.services.advances import recovery_schedule
from test_expenses import Database, Collection


class AdvanceTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(**{name: Collection() for name in ['expenses', 'salary_advances', 'teachers', 'staff', 'students', 'payments', 'additional_income']})
        self.person = ObjectId()
        self.key = f'staff:{self.person}'
        self.db.staff.rows = [dict(_id=self.person, first_name='Helper', salary=10000, status='active')]
        self.user = dict(id='admin', role='admin')
        app = FastAPI()
        app.include_router(advances_router); app.include_router(expenses_router)
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[get_current_user] = lambda: self.user
        self.client = TestClient(app)

    def issue(self, **changes):
        payload = dict(employee_key=self.key, amount=5000, issued_on='2026-04-10', request_id=str(uuid4()))
        response = self.client.post('/api/salary-advances', json={**payload, **changes})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def salary(self, month, amount=10000, status='paid'):
        preview = self.client.post('/api/salary-advances/salary-preview', json=dict(employee_key=self.key, salary_month=month, amount=amount)).json()
        response = self.client.post('/api/expenses', json=dict(category='salary', description='Monthly salary', employee_key=self.key,
            payee='Helper', salary_month=month, paid_on=month + '-28', status=status, amount=amount, expected_advance_deduction=preview['deduction']))
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def balance(self):
        response = self.client.get('/api/salary-advances')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_five_months_and_exact_rounding(self):
        self.assertEqual([r['amount'] for r in recovery_schedule(5000, date(2026, 9, 8))], [1000] * 5)
        self.assertEqual([r['month'] for r in recovery_schedule(5000, date(2026, 12, 8))], ['2027-01', '2027-02', '2027-03', '2027-04', '2027-05'])
        self.assertEqual(sum(round(r['amount'] * 100) for r in recovery_schedule('1000.03', date(2026, 4, 1))), 100003)
        self.issue()
        self.assertEqual(self.salary('2026-04')['advance_deduction'], 0)
        for month in ['2026-05', '2026-06', '2026-07', '2026-08']:
            payment = self.salary(month)
            self.assertEqual((payment['amount'], payment['advance_deduction'], payment['net_paid']), (10000, 1000, 9000))
        self.assertEqual(self.balance()['total_outstanding'], 1000)
        # September can be paid on today's date rather than in the future.
        self.db.expenses.rows.append(dict(_id=ObjectId(), category='salary', status='paid', advance_recoveries=[{'advance_id': self.balance()['items'][0]['id'], 'amount': 1000}]))
        self.assertEqual(self.balance()['items'][0]['status'], 'repaid')

    def test_planning_does_not_recover_and_expense_total_not_doubled(self):
        before = self.client.get('/api/expenses/summary').json()['total_expenses']
        self.issue(issued_on='2026-05-01')
        after = self.client.get('/api/expenses/summary').json()['total_expenses']
        self.assertEqual(after, before)
        entry = self.salary('2026-06', status='planned')
        self.assertEqual(entry['advance_deduction'], 1000)
        self.assertEqual(self.balance()['total_recovered'], 0)
        planned_rows = self.client.get('/api/expenses?page_size=200').json()['items']
        self.assertEqual(sum(r.get('advance_deduction', 0) for r in planned_rows), 5000)
        july = next(r for r in planned_rows if r.get('salary_month') == '2026-07')
        self.assertEqual(july['advance_deduction'], 1000)
        self.client.post('/api/expenses/' + entry['id'] + '/cancel', json={'reason': 'Replace with actual payment'})
        self.salary('2026-06')
        self.assertEqual(self.balance()['total_recovered'], 1000)
        self.assertEqual(self.client.get('/api/expenses/summary').json()['total_expenses'], before)

    def test_partial_salary_cap_and_multiple_advances(self):
        self.issue(); self.issue(amount=2500)
        payment = self.salary('2026-05', amount=400)
        self.assertEqual(payment['advance_deduction'], 400)
        self.assertEqual(payment['net_paid'], 0)
        second = self.salary('2026-05', amount=2000)
        self.assertEqual(second['advance_deduction'], 1100)
        self.assertEqual(second['net_paid'], 900)
        third = self.salary('2026-05', amount=100)
        self.assertEqual(third['advance_deduction'], 0)
        self.assertEqual(self.balance()['total_recovered'], 1500)

    def test_missed_months_cancellation_and_edit_guards(self):
        advance = self.issue()
        payment = self.salary('2026-06')
        self.assertEqual(payment['advance_deduction'], 2000)
        self.assertEqual(self.client.post(f'/api/salary-advances/{advance["id"]}/cancel', json={'reason': 'Incorrect'}).status_code, 409)
        edit = dict(category='salary', description='Changed salary', employee_key=self.key, payee='Helper', salary_month='2026-06', paid_on='2026-06-28', amount=9000)
        self.assertEqual(self.client.put('/api/expenses/' + payment['id'], json=edit).status_code, 409)
        self.assertEqual(self.client.post('/api/expenses/' + payment['id'] + '/cancel', json={'reason': 'Incorrect salary'}).status_code, 200)
        self.assertEqual(self.balance()['total_recovered'], 0)
        self.assertEqual(self.client.post(f'/api/salary-advances/{advance["id"]}/cancel', json={'reason': 'Incorrect'}).status_code, 200)
        self.assertEqual(self.balance()['total_outstanding'], 0)

    def test_idempotency_and_permissions(self):
        rid = str(uuid4())
        first = self.issue(request_id=rid)
        self.assertEqual(self.issue(request_id=rid)['id'], first['id'])
        self.assertEqual(len(self.balance()['items']), 1)
        self.user['role'] = 'teacher'
        self.assertEqual(self.client.post('/api/salary-advances', json=dict(employee_key=self.key, amount=5000, issued_on='2026-04-10', request_id=str(uuid4()))).status_code, 403)
        self.user['role'] = 'staff'
        self.assertEqual(self.client.post(f'/api/salary-advances/{first["id"]}/cancel', json={'reason': 'Incorrect'}).status_code, 403)

    def test_backdating_and_stale_preview_guard(self):
        self.salary('2026-06')
        payload = dict(employee_key=self.key, amount=5000, issued_on='2026-04-10', request_id=str(uuid4()))
        self.assertEqual(self.client.post('/api/salary-advances', json=payload).status_code, 409)
        self.issue(issued_on='2026-06-30')
        response = self.client.post('/api/expenses', json=dict(category='salary', description='Salary', employee_key=self.key, payee='Helper', salary_month='2026-07', paid_on='2026-07-28', amount=10000, expected_advance_deduction=0))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.balance()['total_recovered'], 0)


if __name__ == '__main__':
    unittest.main()
