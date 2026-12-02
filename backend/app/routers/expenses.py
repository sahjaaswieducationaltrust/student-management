"""Paid/planned expense ledger and academic-year income forecast."""
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..config import settings
from ..deps import CurrentUser, DbDep, get_current_user, require_roles
from ..schemas import PaymentMode
from ..services.payments import day_start, day_end
from ..services.finance import academic_period, income_query, expense_rows, payroll_people, as_date, active_fee_students, agreed_fee_total
from ..utils import encode_dates, money, now_utc, serialize, to_object_id
from ..services.advances import lock_employee, payroll_transaction, prepare_salary
from ..services.finance import expense_date
from ..services.salary_autopay import ensure_salaries_posted

Category = Literal['salary', 'activity', 'function', 'purchase', 'student_kit', 'franchise_marketing', 'rent', 'utilities', 'other']


class ExpenseInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    description: str = Field(min_length=1, max_length=250)
    category: Category
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    paid_on: date
    payee: str = Field(min_length=1, max_length=150)
    salary_month: str | None = Field(default=None, pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
    rent_month: str | None = Field(default=None, pattern=r'^[1-9]\d{3}-(0[1-9]|1[0-2])$')
    mode: PaymentMode = PaymentMode.cash
    reference: str = Field(default='', max_length=150)
    notes: str = Field(default='', max_length=2000)
    status: Literal['paid', 'planned'] = 'paid'
    employee_key: str | None = Field(default=None, pattern=r'^(teacher|staff):[0-9a-fA-F]{24}$')
    expected_advance_deduction: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)

    @model_validator(mode='after')
    def validate_payment(self):
        if self.status == 'paid' and self.paid_on > date.today():
            raise ValueError('Payment date cannot be in the future')
        if self.category == 'salary' and not self.salary_month:
            raise ValueError('Salary month is required for salary expenses')
        if self.category != 'salary':
            self.salary_month = None
            self.employee_key = None
        if self.category != 'rent':
            self.rent_month = None
        return self


class CancelInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    reason: str = Field(min_length=3, max_length=500)


router = APIRouter(prefix='/api/expenses', tags=['expenses'], dependencies=[Depends(get_current_user)])
manage = Depends(require_roles('admin', 'staff'))


def period_query(start: date | None, end: date | None) -> dict:
    if start and end and start > end:
        raise HTTPException(422, 'From date must be on or before To date')
    window = {}
    if start:
        window['$gte'] = day_start(start)
    if end:
        window['$lte'] = day_end(end)
    return {'paid_on': window} if window else {}


@router.get('')
async def list_expenses(db: DbDep, date_from: date | None = None, date_to: date | None = None,
                        category: Category | None = None, include_cancelled: bool = False,
                        page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=200)):
    await ensure_salaries_posted(db)
    start, end = date_from or academic_period()[0], date_to or academic_period()[1]
    period_query(start, end)
    rows = [r for r in await expense_rows(db, start, end)
            if (not category or r['category'] == category) and (include_cancelled or not r.get('cancelled'))]
    rows.sort(key=lambda r: (as_date(r['paid_on']), r['id']), reverse=True)
    return {'items': rows[(page - 1) * page_size:page * page_size], 'total': len(rows)}


@router.get('/payroll')
async def payroll(db: DbDep):
    return await payroll_people(db)


async def grouped(collection, query, key):
    cursor = await collection.aggregate([
        {'$match': {**query, 'cancelled': {'$ne': True}}},
        {'$group': {'_id': key, 'amount': {'$sum': '$amount'}}},
        {'$sort': {'_id': 1}},
    ])
    return {r['_id']: money(r['amount']) for r in await cursor.to_list(None)}


@router.get('/summary')
async def financial_summary(db: DbDep, date_from: date | None = None, date_to: date | None = None):
    await ensure_salaries_posted(db)
    start, end = date_from or academic_period()[0], date_to or academic_period()[1]
    period_query(start, end)
    year_start, year_end = academic_period()
    full_year = (start, end) == (year_start, year_end)
    month_key = {'$dateToString': {'format': '%Y-%m', 'date': '$paid_on'}}
    year_collections = await grouped(db.payments, income_query(year_start, year_end), month_key)
    extra_query = {'academic_year': settings.academic_year}
    year_extra = await grouped(db.additional_income, extra_query, month_key)
    income = year_collections if full_year else await grouped(db.payments, income_query(start, end), month_key)
    extra = year_extra if full_year else await grouped(db.additional_income, {**extra_query, **period_query(start, end)}, month_key)
    annual_rows = await expense_rows(db, year_start, year_end)
    period_rows = annual_rows if full_year else await expense_rows(db, start, end)

    def expense_totals(rows):
        expenses, categories, planned_months = {}, {}, {}
        paid_total = planned_total = 0
        for row in rows:
            if row.get('cancelled'):
                continue
            month = expense_date(row).strftime('%Y-%m')
            amount = row['amount']
            expenses[month] = money(expenses.get(month, 0) + amount)
            categories[row['category']] = money(categories.get(row['category'], 0) + amount)
            if row.get('status', 'paid') == 'planned':
                planned_total += amount
                planned_months[month] = money(planned_months.get(month, 0) + amount)
            else:
                paid_total += amount
        return expenses, categories, planned_months, money(paid_total), money(planned_total)

    _, year_categories, _, paid_total, planned_total = expense_totals(annual_rows)
    expenses, period_categories, planned_months, period_paid, period_planned = expense_totals(period_rows)
    agreed = agreed_fee_total(await active_fee_students(db))
    additional = money(sum(year_extra.values()))
    total_income = money(agreed + additional)
    total_expenses = money(paid_total + planned_total)
    return {
        'academic_year': settings.academic_year, 'year_from': year_start, 'year_to': year_end,
        'agreed_fee_income': agreed, 'additional_income': additional,
        'fees_collected': money(sum(year_collections.values())),
        'total_income': total_income, 'total_expenses': total_expenses,
        'net_profit': money(total_income - total_expenses),
        'paid_expenses': paid_total, 'planned_expenses': planned_total,
        'date_from': start, 'date_to': end, 'full_year': full_year,
        'period_expenses': money(period_paid + period_planned),
        'period_paid_expenses': period_paid, 'period_planned_expenses': period_planned,
        'by_category': [{'key': k, 'amount': v} for k, v in year_categories.items()],
        'period_by_category': [{'key': k, 'amount': v} for k, v in period_categories.items()],
        'by_month': [{'month': m, 'collected': income.get(m, 0), 'additional_income': extra.get(m, 0),
                      'expenses': expenses.get(m, 0), 'planned': planned_months.get(m, 0)}
                     for m in sorted(income.keys() | extra.keys() | expenses.keys())],
    }


def expense_doc(payload):
    doc = encode_dates(payload.model_dump(exclude={'expected_advance_deduction'}))
    doc['amount'] = float(payload.amount)
    doc.update(advance_recoveries=[], advance_deduction=0, net_paid=float(payload.amount))
    return doc


async def validate_employee(payload, db):
    if payload.category == 'salary' and not payload.employee_key:
        matches = [p for p in await payroll_people(db) if p['payee'].strip().casefold() == payload.payee.casefold()]
        if len(matches) == 1:
            payload.employee_key = matches[0]['employee_key']
        elif len(matches) > 1:
            raise HTTPException(422, 'Select the employee for this salary payment; more than one employee has this name')
    if payload.employee_key:
        kind, employee_id = payload.employee_key.split(':')
        person = await db['teachers' if kind == 'teacher' else 'staff'].find_one({'_id': to_object_id(employee_id)})
        if not person:
            raise HTTPException(422, 'Employee not found')


@router.post('', status_code=201, dependencies=[manage])
async def create_expense(payload: ExpenseInput, db: DbDep, user: CurrentUser):
    await validate_employee(payload, db)
    async def create(session=None):
        if payload.employee_key:
            await lock_employee(db, payload.employee_key, session)
        doc = await prepare_salary(db, expense_doc(payload), session)
        if doc['advance_deduction'] > 0 and payload.expected_advance_deduction is None:
            raise HTTPException(409, 'Select the employee and review the salary advance deduction before saving.')
        if payload.expected_advance_deduction is not None and float(payload.expected_advance_deduction) != doc['advance_deduction']:
            raise HTTPException(409, 'Advance deductions changed. Refresh the salary preview before saving.')
        doc.update(cancelled=False, created_at=now_utc(), created_by=user['id'])
        result = await db.expenses.insert_one(doc, session=session)
        doc['_id'] = result.inserted_id
        return serialize(doc)
    return await payroll_transaction(db, create) if payload.employee_key else await create()


@router.put('/{expense_id}', dependencies=[manage])
async def update_expense(expense_id: str, payload: ExpenseInput, db: DbDep, user: CurrentUser):
    await validate_employee(payload, db)
    original = await db.expenses.find_one({'_id': to_object_id(expense_id), 'cancelled': {'$ne': True}})
    if not original:
        raise HTTPException(404, 'Active expense not found')
    async def update(session=None):
        for key in sorted({k for k in [original.get('employee_key'), payload.employee_key] if k}):
            await lock_employee(db, key, session)
        old = await db.expenses.find_one({'_id': original['_id'], 'cancelled': {'$ne': True}}, session=session)
        if not old:
            raise HTTPException(404, 'Active expense not found')
        if old.get('advance_recoveries'):
            raise HTTPException(409, 'This salary contains advance recoveries. Cancel it and record the corrected payment to preserve the recovery history.')
        changes = await prepare_salary(db, expense_doc(payload), session, exclude_id=expense_id)
        if changes['advance_deduction'] > 0 and payload.expected_advance_deduction is None:
            raise HTTPException(409, 'Select the employee and review the salary advance deduction before saving.')
        if payload.expected_advance_deduction is not None and float(payload.expected_advance_deduction) != changes['advance_deduction']:
            raise HTTPException(409, 'Advance deductions changed. Refresh the salary preview before saving.')
        doc = await db.expenses.find_one_and_update({'_id': old['_id']},
            {'$set': {**changes, 'updated_at': now_utc(), 'updated_by': user['id']}}, return_document=True, session=session)
        return serialize(doc)
    return await payroll_transaction(db, update) if original.get('employee_key') or payload.employee_key else await update()


@router.post('/{expense_id}/cancel', dependencies=[Depends(require_roles('admin'))])
async def cancel_expense(expense_id: str, payload: CancelInput, db: DbDep, user: CurrentUser):
    original = await db.expenses.find_one({'_id': to_object_id(expense_id), 'cancelled': {'$ne': True}})
    if not original:
        raise HTTPException(404, 'Active expense not found')
    async def cancel(session=None):
        if original.get('employee_key'):
            await lock_employee(db, original['employee_key'], session)
        doc = await db.expenses.find_one_and_update(
            {'_id': original['_id'], 'cancelled': {'$ne': True}},
            {'$set': {'cancelled': True, 'cancel_reason': payload.reason,
                      'cancelled_at': now_utc(), 'cancelled_by': user['id']}}, return_document=True, session=session)
        if not doc:
            raise HTTPException(404, 'Active expense not found')
        return serialize(doc)
    return await payroll_transaction(db, cancel) if original.get('employee_key') else await cancel()
