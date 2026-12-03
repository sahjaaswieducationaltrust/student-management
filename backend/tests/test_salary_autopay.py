"""Offline tests: salaries recorded as paid on the 1st, and advance top-ups.

Uses the in-memory database from test_expenses; never connects to MongoDB.
Run from the backend folder:  .venv\\Scripts\\python.exe tests\\test_salary_autopay.py
"""
import asyncio
import sys
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bson import ObjectId
from fastapi import FastAPI
from fastapi.testclient import TestClient

from test_expenses import Collection, Database  # also switches autopay off by default
from app.config import settings
from app.db import get_db
from app.deps import get_current_user
from app.routers.advances import router as advances_router
from app.routers.expenses import router as expenses_router
from app.services import salary_autopay
from app.services.salary_autopay import due_salaries, post_due_salaries

TODAY = date(2026, 12, 3)


def utc(day):
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


class SalaryAutopayTests(unittest.TestCase):
    def setUp(self):
        settings.salary_autopay_from = '2026-09'
        salary_autopay.reset_guard()
        self.db = Database(**{n: Collection() for n in
                              ['expenses', 'salary_advances', 'teachers', 'staff', 'students',
                               'payments', 'additional_income']})
        self.deepa, self.hanu, self.sita = ObjectId(), ObjectId(), ObjectId()
        self.db.staff.rows = [
            dict(_id=self.deepa, first_name='Deepa', last_name='Kutti', salary=6500, status='active',
                 date_of_joining=utc(date(2026, 6, 1))),
            dict(_id=self.hanu, first_name='Hanupama', salary=6000, status='active',
                 date_of_joining=utc(date(2026, 6, 1))),
            # joins on the 10th: December is not due on the 3rd yet
            dict(_id=self.sita, first_name='Sita', salary=5000, status='active',
                 date_of_joining=utc(date(2026, 12, 10))),
        ]
        self.user = dict(id='admin', role='admin')
        app = FastAPI()
        app.include_router(advances_router)
        app.include_router(expenses_router)
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[get_current_user] = lambda: self.user
        self.client = TestClient(app)

    def tearDown(self):
        settings.salary_autopay_from = ''
        salary_autopay.reset_guard()

    def key(self, oid):
        return f'staff:{oid}'

    def post(self, today=TODAY):
        return asyncio.run(post_due_salaries(self.db, today))

    def salaries(self, oid):
        return sorted((e['salary_month'], e['amount'], e.get('advance_deduction', 0), e.get('cancelled', False))
                      for e in self.db.expenses.rows
                      if e.get('employee_key') == self.key(oid) and e['category'] == 'salary')

    def advance(self, oid, amount, issued_on, months=5):
        r = self.client.post('/api/salary-advances', json=dict(
            employee_key=self.key(oid), amount=amount, issued_on=issued_on, months=months,
            request_id=str(uuid4())))
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def test_posts_each_started_month_once(self):
        created = self.post()
        months = sorted({e['salary_month'] for e in created})
        self.assertEqual(months, ['2026-09', '2026-10', '2026-11', '2026-12'])
        self.assertEqual(self.salaries(self.deepa)[0], ('2026-09', 6500.0, 0, False))
        entry = next(e for e in self.db.expenses.rows if e['salary_month'] == '2026-12')
        self.assertEqual((entry['status'], entry['paid_on'].date(), entry['created_by']),
                         ('paid', date(2026, 12, 1), 'system'))
        self.assertTrue(entry['automatic_payment'])
        self.assertEqual(self.salaries(self.sita), [])  # joins 10 Dec
        self.assertEqual(self.post(), [])  # second run adds nothing
        self.assertEqual(len(self.post(date(2026, 12, 10))), 1)  # Sita on her joining day

    def test_starts_at_configured_month(self):
        settings.salary_autopay_from = '2026-12'
        self.post()
        self.assertEqual([m for m, *_ in self.salaries(self.deepa)], ['2026-12'])
        settings.salary_autopay_from = ''
        self.assertEqual(asyncio.run(due_salaries(self.db, TODAY)), [])

    def test_leaves_months_with_any_entry_alone(self):
        rows = self.db.expenses.rows
        # Deepa: September already paid by hand; October partly paid; November cancelled.
        rows.append(dict(_id=ObjectId(), category='salary', salary_month='2026-09', amount=6500,
                         status='paid', employee_key=self.key(self.deepa), payee='Deepa Kutti',
                         paid_on=utc(date(2026, 9, 1)), cancelled=False))
        rows.append(dict(_id=ObjectId(), category='salary', salary_month='2026-10', amount=3000,
                         status='paid', employee_key=self.key(self.deepa), payee='Deepa Kutti',
                         paid_on=utc(date(2026, 10, 1)), cancelled=False))
        rows.append(dict(_id=ObjectId(), category='salary', salary_month='2026-11', amount=6500,
                         status='paid', employee_key=self.key(self.deepa), payee='Deepa Kutti',
                         paid_on=utc(date(2026, 11, 1)), cancelled=True))
        # Hanupama: an older name-only entry for September.
        rows.append(dict(_id=ObjectId(), category='salary', salary_month='2026-09', amount=6000,
                         status='paid', payee='hanupama', paid_on=utc(date(2026, 9, 1)), cancelled=False))
        self.post()
        deepa_auto = [e['salary_month'] for e in rows
                      if e.get('employee_key') == self.key(self.deepa) and e.get('automatic_payment')]
        self.assertEqual(deepa_auto, ['2026-12'])
        hanu_auto = sorted(e['salary_month'] for e in rows
                           if e.get('employee_key') == self.key(self.hanu) and e.get('automatic_payment'))
        self.assertEqual(hanu_auto, ['2026-10', '2026-11', '2026-12'])

    def test_cancelled_auto_entry_is_not_posted_again(self):
        self.post()
        entry = next(e for e in self.db.expenses.rows if e['salary_month'] == '2026-11'
                     and e['employee_key'] == self.key(self.hanu))
        r = self.client.post(f"/api/expenses/{entry['_id']}/cancel", json={'reason': 'Was on leave'})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.post(date(2026, 12, 4)), [])

    def test_advance_recoveries_follow_the_schedule(self):
        # The live register: advances first, then September paid by hand with 1,000 recovered.
        a1 = self.advance(self.hanu, 5000, '2026-08-15')
        self.advance(self.deepa, 10000, '2026-09-02')
        self.advance(self.deepa, 3500, '2026-10-07')
        self.advance(self.hanu, 10000, '2026-11-01')
        self.db.expenses.rows.append(dict(
            _id=ObjectId(), category='salary', salary_month='2026-09', amount=6000, status='paid',
            employee_key=self.key(self.hanu), payee='Hanupama', paid_on=utc(date(2026, 9, 1)),
            cancelled=False, advance_recoveries=[{'advance_id': a1['id'], 'amount': 1000.0}],
            advance_deduction=1000.0))
        self.post()
        hanu = {m: d for m, _, d, _ in self.salaries(self.hanu)}
        deepa = {m: d for m, _, d, _ in self.salaries(self.deepa)}
        self.assertEqual(hanu, {'2026-09': 1000.0, '2026-10': 1000.0, '2026-11': 1000.0, '2026-12': 3000.0})
        self.assertEqual(deepa, {'2026-09': 0, '2026-10': 2000.0, '2026-11': 2700.0, '2026-12': 2700.0})
        register = self.client.get('/api/salary-advances').json()
        self.assertEqual(register['total_recovered'], 1000 + 1000 + 1000 + 3000 + 2000 + 2700 + 2700)

    def test_list_endpoints_trigger_posting(self):
        salary_autopay.reset_guard()
        original = salary_autopay.date

        class FixedDate(date):
            @classmethod
            def today(cls):
                return TODAY

        salary_autopay.date = FixedDate
        try:
            self.assertEqual(self.client.get('/api/expenses').status_code, 200)
        finally:
            salary_autopay.date = original
        self.assertTrue(any(e.get('automatic_payment') for e in self.db.expenses.rows))


class TopUpTests(unittest.TestCase):
    def setUp(self):
        settings.salary_autopay_from = ''
        self.db = Database(**{n: Collection() for n in
                              ['expenses', 'salary_advances', 'teachers', 'staff', 'students',
                               'payments', 'additional_income']})
        self.person = ObjectId()
        self.key = f'staff:{self.person}'
        self.db.staff.rows = [dict(_id=self.person, first_name='Hanupama', salary=6000, status='active')]
        app = FastAPI()
        app.include_router(advances_router)
        app.include_router(expenses_router)
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[get_current_user] = lambda: dict(id='admin', role='admin')
        self.client = TestClient(app)

    def issue(self, **kw):
        body = dict(employee_key=self.key, amount=5000, issued_on='2026-08-15', request_id=str(uuid4()))
        body.update(kw)
        r = self.client.post('/api/salary-advances', json=body)
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def top_up(self, advance_id, **kw):
        body = dict(amount=5000, issued_on='2026-10-10', months=4, request_id=str(uuid4()))
        body.update(kw)
        return self.client.post(f'/api/salary-advances/{advance_id}/top-up', json=body)

    def test_months_choice_on_new_advance(self):
        adv = self.issue(months=3, amount=3000)
        self.assertEqual([(r['month'], r['amount']) for r in adv['schedule']],
                         [('2026-09', 1000.0), ('2026-10', 1000.0), ('2026-11', 1000.0)])
        r = self.client.post('/api/salary-advances', json=dict(
            employee_key=self.key, amount=1000, issued_on='2026-08-15', months=13, request_id=str(uuid4())))
        self.assertEqual(r.status_code, 422)

    def paid_salary(self, month, recovered, advance_id):
        self.db.expenses.rows.append(dict(
            _id=ObjectId(), category='salary', salary_month=month, amount=6000, status='paid',
            employee_key=self.key, payee='Hanupama', paid_on=utc(date(int(month[:4]), int(month[5:]), 1)),
            cancelled=False, advance_recoveries=[{'advance_id': advance_id, 'amount': recovered}],
            advance_deduction=recovered))

    def test_top_up_keeps_recovered_history_and_spreads_the_rest(self):
        adv = self.issue()  # Sep..Jan 1,000 each
        self.paid_salary('2026-09', 1000.0, adv['id'])
        self.paid_salary('2026-10', 1000.0, adv['id'])
        r = self.top_up(adv['id'], issued_on='2026-10-10')
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        self.assertEqual(out['amount'], 10000.0)
        self.assertEqual(out['original_amount'], 5000.0)
        self.assertEqual([(s['month'], s['amount']) for s in out['schedule']],
                         [('2026-09', 1000.0), ('2026-10', 1000.0), ('2026-11', 2000.0),
                          ('2026-12', 2000.0), ('2027-01', 2000.0), ('2027-02', 2000.0)])
        self.assertEqual(sum(s['amount'] for s in out['schedule']), 10000.0)
        self.assertEqual(len(out['top_ups']), 1)
        register = self.client.get('/api/salary-advances').json()
        self.assertEqual((register['total_advanced'], register['total_outstanding']), (10000.0, 8000.0))

    def test_top_up_is_idempotent_and_guarded(self):
        adv = self.issue()
        rid = str(uuid4())
        self.assertEqual(self.top_up(adv['id'], request_id=rid).status_code, 200)
        self.assertEqual(self.top_up(adv['id'], request_id=rid).json()['amount'], 10000.0)
        self.assertEqual(self.top_up(adv['id'], issued_on='2026-08-01').status_code, 422)
        self.assertEqual(self.top_up(adv['id'], issued_on='2099-01-01').status_code, 422)
        # A salary already recorded in the new recovery period blocks a backdated top-up.
        self.db.expenses.rows.append(dict(_id=ObjectId(), category='salary', salary_month='2026-11',
                                          amount=6000, status='paid', employee_key=self.key,
                                          payee='Hanupama', paid_on=utc(date(2026, 11, 1)), cancelled=False))
        self.assertEqual(self.top_up(adv['id']).status_code, 409)

    def test_missed_instalments_are_re_spread_not_piled_up(self):
        adv = self.issue()  # Sep..Jan, nothing recovered yet
        out = self.top_up(adv['id'], amount=0, months=2).json()
        self.assertEqual(out['amount'], 5000.0)
        self.assertEqual([(s['month'], s['amount']) for s in out['schedule']],
                         [('2026-11', 2500.0), ('2026-12', 2500.0)])

    def test_fixed_monthly_amount_queued_after_an_earlier_advance(self):
        # Deepa: 10,000 at 2,000/month from Oct, then 3,500 more on 7 Oct.
        first = self.issue(amount=10000, issued_on='2026-09-02')
        second = self.issue(amount=3500, issued_on='2026-10-07')
        self.assertEqual(first['schedule'][-1]['month'], '2027-02')
        out = self.top_up(second['id'], amount=0, issued_on='2026-10-07',
                          monthly_amount=2000, start_month='2027-03').json()
        self.assertEqual([(s['month'], s['amount']) for s in out['schedule']],
                         [('2027-03', 2000.0), ('2027-04', 1500.0)])
        self.assertEqual(out['top_ups'][-1]['monthly_amount'], 2000.0)
        # Combined deduction stays at 2,000 a month.
        for month in ['2026-10', '2026-11', '2026-12', '2027-01', '2027-02', '2027-03', '2027-04', '2027-05']:
            preview = self.client.post('/api/salary-advances/salary-preview', json=dict(
                employee_key=self.key, salary_month=month, amount=6000)).json()
            expected = {'2027-04': 1500.0, '2027-05': 0.0}.get(month, 2000.0)
            self.assertEqual(preview['deduction'], expected, month)
            if expected:
                self.paid_salary(month, expected, first['id'] if month < '2027-03' else second['id'])

    def test_start_month_cannot_be_before_the_date(self):
        adv = self.issue()
        r = self.top_up(adv['id'], amount=0, issued_on='2026-10-10', start_month='2026-10')
        self.assertEqual(r.status_code, 422)

    def test_staff_can_top_up_teachers_cannot(self):
        adv = self.issue()
        self.client.app.dependency_overrides[get_current_user] = lambda: dict(id='t', role='teacher')
        self.assertEqual(self.top_up(adv['id']).status_code, 403)


if __name__ == '__main__':
    unittest.main()
