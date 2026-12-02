from datetime import date
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..deps import CurrentUser, DbDep, get_current_user, require_roles
from ..schemas import PaymentMode
from ..services.advances import (DEFAULT_RECOVERY_MONTHS, cents, describe_advance, lock_employee,
                                 next_month, payroll_transaction, recovery_schedule,
                                 recovery_totals, respread_schedule, salary_deductions,
                                 salary_recorded_from)
from ..utils import encode_dates, now_utc, person_name, serialize, to_object_id
from ..services.salary_autopay import ensure_salaries_posted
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
    # How many salaries the advance is recovered from, starting next month.
    months: int = Field(default=DEFAULT_RECOVERY_MONTHS, ge=1, le=12)
    request_id: UUID

    @model_validator(mode='after')
    def validate_date(self):
        if self.issued_on > date.today():
            raise ValueError('Record an advance only after it has been paid')
        return self


class TopUpInput(BaseModel):
    """More money on an existing advance, and/or a new number of recovery months.

    An amount of 0 only re-spreads what is still to be recovered.
    """
    model_config = ConfigDict(str_strip_whitespace=True)
    amount: Decimal = Field(default=Decimal(0), ge=0, max_digits=12, decimal_places=2)
    issued_on: date
    months: int = Field(default=DEFAULT_RECOVERY_MONTHS, ge=1, le=12)
    mode: PaymentMode = PaymentMode.cash
    reference: str = Field(default='', max_length=150)
    notes: str = Field(default='', max_length=2000)
    request_id: UUID

    @model_validator(mode='after')
    def validate_date(self):
        if self.issued_on > date.today():
            raise ValueError('Record a top-up only after it has been paid')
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
    await ensure_salaries_posted(db)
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
        schedule = recovery_schedule(payload.amount, payload.issued_on, payload.months)
        # Backdating must not silently alter salary payments already posted.
        entries = await db.expenses.find({'category': 'salary', 'cancelled': {'$ne': True}}, session=session).to_list(None)
        name = person_name(person.get('first_name'), person.get('last_name'))
        if salary_recorded_from(entries, payload.employee_key, name, schedule[0]['month']):
            raise HTTPException(409, 'Salary has already been recorded in the recovery period. Use the actual current advance date or correct those salary entries first.')
        doc = {**encode_dates(payload.model_dump(exclude={'request_id'})), 'amount': float(payload.amount),
               'request_id': str(payload.request_id), 'payee': name, 'schedule': schedule,
               'cancelled': False, 'created_at': now_utc(), 'created_by': user['id']}
        result = await db.salary_advances.insert_one(doc, session=session)
        doc['_id'] = result.inserted_id
        return serialize(doc)
    return await payroll_transaction(db, issue)


@router.post('/{advance_id}/top-up', dependencies=[Depends(require_roles('admin', 'staff'))])
async def top_up_advance(advance_id: str, payload: TopUpInput, db: DbDep, user: CurrentUser):
    """Add money to an advance and/or choose how many months the balance is recovered over.

    Instalments already due are kept; the rest of the (new) total is spread
    equally from the month after the top-up date. Recoveries already taken
    from salaries are never changed.
    """
    async def top_up(session):
        doc = await db.salary_advances.find_one({'_id': to_object_id(advance_id), 'cancelled': {'$ne': True}}, session=session)
        if not doc:
            raise HTTPException(404, 'Active advance not found')
        person = await lock_employee(db, doc['employee_key'], session)
        request_id = str(payload.request_id)
        if any(t.get('request_id') == request_id for t in doc.get('top_ups', [])):
            return serialize(doc)  # the same click arriving twice
        if payload.issued_on < doc['issued_on'].date():
            raise HTTPException(422, 'The top-up date cannot be before the original advance')
        first_month = next_month(payload.issued_on.isoformat()[:7])
        entries = await db.expenses.find({'category': 'salary', 'cancelled': {'$ne': True}}, session=session).to_list(None)
        name = person_name(person.get('first_name'), person.get('last_name'))
        if salary_recorded_from(entries, doc['employee_key'], name, first_month):
            raise HTTPException(409, f'Salary from {first_month} is already recorded for this employee. Use the actual top-up date.')
        recovered = recovery_totals(entries).get(str(doc['_id']), 0)
        new_total = round(doc['amount'] + float(payload.amount), 2)
        if payload.amount == 0 and cents(new_total) <= recovered:
            raise HTTPException(422, 'This advance is already fully recovered')
        schedule = respread_schedule(doc['schedule'], new_total, first_month, payload.months)
        event = {**encode_dates(payload.model_dump(exclude={'request_id'})), 'amount': float(payload.amount),
                 'request_id': request_id, 'created_at': now_utc(), 'created_by': user['id']}
        updated = await db.salary_advances.find_one_and_update(
            {'_id': doc['_id']},
            {'$set': {'amount': new_total, 'schedule': schedule, 'updated_at': now_utc(),
                      'original_amount': doc.get('original_amount', doc['amount'])},
             '$push': {'top_ups': event}},
            return_document=True, session=session)
        return serialize(updated)
    return await payroll_transaction(db, top_up)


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
