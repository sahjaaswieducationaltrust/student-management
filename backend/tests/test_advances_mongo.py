"""Transaction/race check in a new, isolated temporary database on the configured MongoDB server.

Never uses the school's database. Run from backend with the venv Python.
"""
import asyncio
import sys
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bson import ObjectId
from fastapi import HTTPException
from pymongo import AsyncMongoClient
from app.config import settings
from app.routers.advances import AdvanceInput, issue_advance, list_advances, cancel_advance
from app.routers.expenses import ExpenseInput, CancelInput, create_expense, cancel_expense


async def main():
    temp_name = 'advance_test_' + uuid4().hex[:12]
    assert temp_name.startswith('advance_test_') and temp_name != settings.mongodb_db
    async with AsyncMongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=10000) as client:
        db = client[temp_name]
        created_database = False
        try:
            await db.salary_advances.create_index('request_id', unique=True)
            created_database = True
            await db.expenses.create_index('employee_key')
            employee_id = ObjectId()
            key = f'staff:{employee_id}'
            await db.staff.insert_one(dict(_id=employee_id, first_name='Transaction Test', status='active', salary=10000))
            user = dict(id='isolated-test', role='admin')
            advance = await issue_advance(AdvanceInput(employee_key=key, amount=5000, issued_on='2026-05-15', request_id=uuid4()), db, user)
            def salary():
                return ExpenseInput(category='salary', employee_key=key, amount=10000, payee='Transaction Test',
                                    salary_month='2026-06', paid_on='2026-06-28', description='Isolated test', expected_advance_deduction=1000)
            results = await asyncio.gather(create_expense(salary(), db, user), create_expense(salary(), db, user), return_exceptions=True)
            saved = [r for r in results if isinstance(r, dict)]
            conflicts = [r for r in results if isinstance(r, HTTPException) and r.status_code == 409]
            assert len(saved) == 1 and len(conflicts) == 1, 'Concurrent salary saves must apply only one installment'
            assert saved[0]['amount'] == 10000 and saved[0]['net_paid'] == 9000
            balances = await list_advances(db)
            assert balances['total_recovered'] == 1000 and balances['total_outstanding'] == 4000
            await cancel_expense(saved[0]['id'], CancelInput(reason='Test reversal'), db, user)
            assert (await list_advances(db))['total_outstanding'] == 5000
            await cancel_advance(advance['id'], CancelInput(reason='Test reversal'), db, user)
            assert (await list_advances(db))['total_outstanding'] == 0
            print('PASS: MongoDB transactions, simultaneous salary saves, single recovery, cancellation reversal.')
        finally:
            if created_database:
                await client.drop_database(temp_name)
                print('Isolated test database removed; school data untouched.')


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except Exception as error:
        print('Transaction test failed:', type(error).__name__)
        if hasattr(error, 'code'):
            print('MongoDB code:', error.code, 'Message:', (getattr(error, 'details', None) or {}).get('errmsg', ''))
        raise SystemExit(1)
