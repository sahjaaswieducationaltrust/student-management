from datetime import date
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..deps import CurrentUser, DbDep, get_current_user, require_roles
from ..schemas import PaymentMode
from ..services.advances import (describe_advance, lock_employee, payroll_transaction,
                                 recovery_schedule, recovery_totals, salary_deductions)
from ..utils import encode_dates, now_utc, person_name, serialize, to_object_id
from .expenses import CancelInput

router = APIRouter(prefix='/api/salary-advances', tags=['salary advances'], dependencies=[Depends(get_current_user)])


class AdvanceInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    employee_key: str = Field(pattern=r'^(teacher|staff):[0-9a-fA-F]{24}$')
    amount: Decimal = Field(ge=1, max_digits=12, decimal_places=2)
    issued_on: date
    mode: PaymentMode = PaymentMode.cash
    reference: str = Field(default='', max_length=150)
    notes: str = Field(default='', max_length=2000)
    request_id: UUID

    @model_validator(mode='after')
    def validate_date(self):
        if self.issued_on > date.today():
            raise ValueError('Record an advance only after it has been paid')
        return self


class SalaryPreview(BaseModel):
    employee_key: str = Field(pattern=r'^(teacher|staff):[0-9a-fA-F]{24}$')
    salary_month: str = Field(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)


@router.post('/salary-preview')
async def preview_salary(payload: SalaryPreview, db: DbDep):
    deductions = await salary_deductions(db, payload.employee_key, payload.salary_month, float(payload.amount))
    total = round(sum(r['amount'] for r in deductions), 2)
    return {'gross': float(payload.amount), 'deduction': total,
            'net_paid': round(float(payload.amount) - total, 2), 'recoveries': deductions}


@router.get('')
async def list_advances(db: DbDep):
    docs = await db.salary_advances.find({}).sort('issued_on', -1).to_list(None)
    expenses = await db.expenses.find({}).to_list(None)
    items = [describe_advance(serialize(r), expenses) for r in docs]
    active = [r for r in items if not r.get('cancelled')]
    return {'items': items, 'total_advanced': round(sum(r['amount'] for r in active), 2),
            'total_recovered': round(sum(r['recovered'] for r in active), 2),
            'total_outstanding': round(sum(r['outstanding'] for r in active), 2)}


@router.post('', status_code=201, dependencies=[Depends(require_roles('admin', 'staff'))])
async def issue_advance(payload: AdvanceInput, db: DbDep, user: CurrentUser):
    async def issue(session):
        person = await lock_employee(db, payload.employee_key, session)
        existing = await db.salary_advances.find_one({'request_id': str(payload.request_id)}, session=session)
        if existing:
            if existing['employee_key'] != payload.employee_key or existing['amount'] != float(payload.amount) or existing['issued_on'].date() != payload.issued_on:
                raise HTTPException(409, 'This request ID was already used for another advance')
            return serialize(existing)
        if person.get('status') != 'active' or person.get('salary', 0) <= 0:
            raise HTTPException(422, 'Choose an active employee with a saved salary')
        schedule = recovery_schedule(payload.amount, payload.issued_on)
        # Backdating must not silently alter salary payments already posted.
        entries = await db.expenses.find({'category': 'salary', 'cancelled': {'$ne': True}}, session=session).to_list(None)
        name = person_name(person.get('first_name'), person.get('last_name'))
        if any(e.get('status', 'paid') == 'paid' and
               (e.get('employee_key') == payload.employee_key or (not e.get('employee_key') and e.get('payee', '').casefold() == name.casefold())) and
               e.get('salary_month', '') >= schedule[0]['month'] for e in entries):
            raise HTTPException(409, 'Salary has already been recorded in the recovery period. Use the actual current advance date or correct those salary entries first.')
        doc = {**encode_dates(payload.model_dump(exclude={'request_id'})), 'amount': float(payload.amount),
               'request_id': str(payload.request_id), 'payee': name, 'schedule': schedule,
               'cancelled': False, 'created_at': now_utc(), 'created_by': user['id']}
        result = await db.salary_advances.insert_one(doc, session=session)
        doc['_id'] = result.inserted_id
        return serialize(doc)
    return await payroll_transaction(db, issue)


@router.post('/{advance_id}/cancel', dependencies=[Depends(require_roles('admin'))])
async def cancel_advance(advance_id: str, payload: CancelInput, db: DbDep, user: CurrentUser):
    async def cancel(session):
        doc = await db.salary_advances.find_one({'_id': to_object_id(advance_id), 'cancelled': {'$ne': True}}, session=session)
        if not doc:
            raise HTTPException(404, 'Active advance not found')
        await lock_employee(db, doc['employee_key'], session)
        expenses = await db.expenses.find({}, session=session).to_list(None)
        if recovery_totals(expenses).get(advance_id, 0):
            raise HTTPException(409, 'This advance has salary recoveries. Correct those salary payments before cancelling the advance.')
        updated = await db.salary_advances.find_one_and_update({'_id': doc['_id']},
            {'$set': {'cancelled': True, 'cancel_reason': payload.reason, 'cancelled_at': now_utc(), 'cancelled_by': user['id']}},
            return_document=True, session=session)
        return serialize(updated)
    return await payroll_transaction(db, cancel)
