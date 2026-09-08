import unittest
from datetime import date

from fastapi import HTTPException
from app.services.employment import validate_employment
from app.services.finance import salary_allowances


class EmploymentTests(unittest.TestCase):
    def test_departed_employee_history_and_cutoff(self):
        person = dict(employee_key='staff:example', payee='Former employee', salary=10000,
                      status='inactive', date_of_joining='2026-06-01', relieving_date='2026-08-31')
        rows = salary_allowances([person], [], date(2026, 6, 1), date(2027, 4, 30))
        self.assertEqual([r['salary_month'] for r in rows], ['2026-06', '2026-07', '2026-08'])
        paid = [dict(rows[0], status='paid')]
        remaining = salary_allowances([person], paid, date(2026, 6, 1), date(2027, 4, 30))
        self.assertEqual(sum(r['amount'] for r in paid + remaining), 30000)
        self.assertEqual(paid[0]['status'], 'paid')
        person['relieving_date'] = None
        self.assertEqual(salary_allowances([person], paid, date(2026, 6, 1), date(2027, 4, 30)), [])

    def test_dates(self):
        for person in [dict(status='inactive'), dict(date_of_joining='2026-06-01', relieving_date='2026-05-31')]:
            with self.assertRaises(HTTPException):
                validate_employment(person)
        validate_employment(dict(status='inactive', date_of_joining='2026-06-01', relieving_date='2026-08-31'))


if __name__ == '__main__':
    unittest.main()
