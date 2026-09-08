"""Additional income outside the students' existing fee agreements."""
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..config import settings
from ..deps import CurrentUser, DbDep, get_current_user, require_roles
from ..schemas import PaymentMode
from ..utils import encode_dates, money, now_utc, serialize, to_object_id
from .expenses import CancelInput, period_query

IncomeCategory = Literal['daycare', 'special_class', 'tuition', 'karate', 'other']


class IncomeInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    description: str = Field(min_length=1, max_length=250)
    category: IncomeCategory
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    paid_on: date
    payer: str = Field(min_length=1, max_length=150)
    academic_year: str = Field(default_factory=lambda: settings.academic_year, pattern=r'^\d{4}-\d{2}$')
    status: Literal['received', 'expected'] = 'received'
    mode: PaymentMode = PaymentMode.cash
    reference: str = Field(default='', max_length=150)
    notes: str = Field(default='', max_length=2000)

    @model_validator(mode='after')
    def validate_income(self):
        if self.status == 'received' and self.paid_on > date.today():
            raise ValueError('Received income cannot have a future date; choose Expected')
        if (int(self.academic_year[:4]) + 1) % 100 != int(self.academic_year[-2:]):
            raise ValueError('Academic year must contain consecutive years, e.g. 2026-27')
        return self


router = APIRouter(prefix='/api/income', tags=['additional income'], dependencies=[Depends(get_current_user)])
manage = Depends(require_roles('admin', 'staff'))


@router.get('')
async def list_income(db: DbDep, date_from: date | None = None, date_to: date | None = None,
                      academic_year: str = Query(default=settings.academic_year, pattern=r'^\d{4}-\d{2}$'),
                      category: IncomeCategory | None = None, include_cancelled: bool = False,
                      page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=200)):
    query = {**period_query(date_from, date_to), 'academic_year': academic_year}
    if category:
        query['category'] = category
    if not include_cancelled:
        query['cancelled'] = {'$ne': True}
    rows = await db.additional_income.find(query).sort([('paid_on', -1), ('_id', -1)]).skip((page - 1) * page_size).limit(page_size).to_list(page_size)
    cursor = await db.additional_income.aggregate([
        {'$match': {**query, 'cancelled': {'$ne': True}}},
        {'$group': {'_id': '$status', 'amount': {'$sum': '$amount'}}},
    ])
    amounts = {r['_id']: money(r['amount']) for r in await cursor.to_list(None)}
    return {'items': [serialize(r) for r in rows], 'total': await db.additional_income.count_documents(query),
            'total_amount': money(sum(amounts.values())), 'received': amounts.get('received', 0), 'expected': amounts.get('expected', 0)}


def income_doc(payload):
    return {**encode_dates(payload.model_dump()), 'amount': float(payload.amount)}


@router.post('', status_code=201, dependencies=[manage])
async def create_income(payload: IncomeInput, db: DbDep, user: CurrentUser):
    doc = {**income_doc(payload), 'cancelled': False, 'created_at': now_utc(), 'created_by': user['id']}
    result = await db.additional_income.insert_one(doc)
    doc['_id'] = result.inserted_id
    return serialize(doc)


@router.put('/{income_id}', dependencies=[manage])
async def update_income(income_id: str, payload: IncomeInput, db: DbDep, user: CurrentUser):
    doc = await db.additional_income.find_one_and_update(
        {'_id': to_object_id(income_id, 'income id'), 'cancelled': {'$ne': True}},
        {'$set': {**income_doc(payload), 'updated_at': now_utc(), 'updated_by': user['id']}}, return_document=True)
    if not doc:
        raise HTTPException(404, 'Active income entry not found')
    return serialize(doc)


@router.post('/{income_id}/cancel', dependencies=[Depends(require_roles('admin'))])
async def cancel_income(income_id: str, payload: CancelInput, db: DbDep, user: CurrentUser):
    doc = await db.additional_income.find_one_and_update(
        {'_id': to_object_id(income_id, 'income id'), 'cancelled': {'$ne': True}},
        {'$set': {'cancelled': True, 'cancel_reason': payload.reason,
                  'cancelled_at': now_utc(), 'cancelled_by': user['id']}}, return_document=True)
    if not doc:
        raise HTTPException(404, 'Active income entry not found')
    return serialize(doc)
