"""Offline API checks for payment types and mid-term admissions.

Uses the in-memory database from test_expenses; never connects to MongoDB.
Run from the backend folder:  .venv\\Scripts\\python.exe -m unittest tests.test_payment_types
"""
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bson import ObjectId
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.db import get_db
from app.deps import get_current_user
from app.routers import students as students_router
from app.services.payments import day_start
from tests.test_expenses import Collection as _Collection, Database


class Collection(_Collection):
    async def find_one(self, query, projection=None, **kwargs):
        return await super().find_one(query, **kwargs)

STUDENT = dict(
    first_name="Test",
    last_name="Child",
    gender="male",
    date_of_birth="2022-05-01",
    guardian={"primary_phone": "9999999999"},
)


class PaymentTypeTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(students=Collection(), classrooms=Collection(), payments=Collection())
        self.class_id = ObjectId()
        self.db.classrooms.rows = [dict(
            _id=self.class_id, name="Nursery - 1", academic_year="2026-27",
            fee_components=[{"name": "Annual fee", "amount": 48000, "frequency": "annual"}],
        )]

        # The in-memory aggregate does not implement $in/$sum the way Mongo
        # does, so sum receipts directly; the router code under test is unchanged.
        async def paid_totals(db, ids):
            out = {}
            for p in self.db.payments.rows:
                if p["student_id"] in ids and not p.get("cancelled"):
                    out[p["student_id"]] = out.get(p["student_id"], 0) + p["amount"]
            return out

        self._real_paid_totals = students_router.paid_totals
        students_router.paid_totals = paid_totals

        app = FastAPI()
        app.include_router(students_router.router)
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[get_current_user] = lambda: {"id": "t", "role": "admin", "name": "T"}
        self.client = TestClient(app)

    def tearDown(self):
        students_router.paid_totals = self._real_paid_totals

    def enrol(self, **extra):
        body = {**STUDENT, "classroom_id": str(self.class_id), "admission_no": f"T{ObjectId()}", **extra}
        response = self.client.post("/api/students", json=body)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def pay(self, student_id, amount):
        self.db.payments.rows.append(dict(
            _id=ObjectId(), student_id=student_id, amount=amount,
            paid_on=day_start(date(2026, 11, 24)),
        ))

    def test_midterm_enrolment_with_two_instalments(self):
        child = self.enrol(admission_date="2026-11-24", agreed_fee=22600,
                           payment_schedule="installments_2")
        plan = child["fee_plan"]
        self.assertEqual(plan["payment_schedule"], "installments_2")
        self.assertEqual([(i["due_date"], i["amount"]) for i in plan["installments"]],
                         [("2026-11-24", 11300.0), ("2027-01-01", 11300.0)])
        self.assertEqual(child["payment_type_label"], "2 instalments")
        self.assertEqual(child["admission_type"], "midterm")
        self.assertEqual(child["admission_label"], "Mid-term · Nov 2026")

    def test_older_enrolment_without_type_keeps_class_schedule(self):
        child = self.enrol(admission_date="2025-06-02", agreed_fee=44000)
        plan = child["fee_plan"]
        self.assertIsNone(plan["payment_schedule"])
        self.assertEqual([(i["due_date"], i["amount"]) for i in plan["installments"]],
                         [("2026-04-01", 44000.0)])
        self.assertEqual(child["payment_type_label"], "Full payment")
        self.assertEqual(child["admission_label"], "Start of year")

    def test_switching_type_keeps_total_and_payments(self):
        child = self.enrol(admission_date="2026-08-15", agreed_fee=48000)
        self.pay(child["id"], 28600)
        self.db.students.rows[0]["next_due_override"] = day_start(date(2026, 8, 31))

        response = self.client.post(f"/api/students/{child['id']}/fee-plan", json={
            "agreed_fee": 48000, "payment_schedule": "monthly",
        })
        self.assertEqual(response.status_code, 200, response.text)
        out = response.json()
        self.assertEqual(out["fee_plan"]["net_payable"], 48000.0)
        self.assertEqual(len(out["fee_plan"]["installments"]), 8)  # Aug..Mar
        self.assertEqual(out["fee_summary"]["total_paid"], 28600.0)
        self.assertEqual(out["fee_summary"]["balance"], 19400.0)
        self.assertIsNone(out["next_due_override"])  # old desk date belonged to the lump sum
        self.assertEqual(out["payment_type_label"], "Monthly")
        self.assertEqual(len(self.db.payments.rows), 1)

        # Re-saving the agreement without a type keeps monthly.
        again = self.client.post(f"/api/students/{child['id']}/fee-plan", json={"agreed_fee": 48000})
        self.assertEqual(again.json()["fee_plan"]["payment_schedule"], "monthly")

    def test_editing_admission_date_redates_but_keeps_total(self):
        child = self.enrol(admission_date="2026-04-01", agreed_fee=40000,
                           payment_schedule="installments_3")
        response = self.client.patch(f"/api/students/{child['id']}", json={"admission_date": "2026-11-28"})
        self.assertEqual(response.status_code, 200, response.text)
        plan = response.json()["fee_plan"]
        self.assertEqual(plan["net_payable"], 40000.0)
        self.assertEqual(plan["payment_schedule"], "installments_3")
        self.assertEqual(plan["installments"][0]["due_date"], "2026-11-28")

    def test_unknown_type_rejected(self):
        body = {**STUDENT, "classroom_id": str(self.class_id), "admission_no": "TX",
                "payment_schedule": "weekly"}
        self.assertEqual(self.client.post("/api/students", json=body).status_code, 422)


class FixedMonthlyTests(PaymentTypeTests):
    """Monthly with a fixed amount: the first instalment carries the rest (kit, earlier months)."""

    def test_aarna_structure(self):
        # 3,600 a month for 10 months + 7,000 kit = 43,000; joined 15 Aug, pays monthly.
        child = self.enrol(admission_date="2026-08-15", agreed_fee=48000)
        self.pay(child["id"], 28600)
        r = self.client.post(f"/api/students/{child['id']}/fee-plan", json={
            "agreed_fee": 43000, "payment_schedule": "monthly", "monthly_amount": 3600})
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        rows = [(i["due_date"], i["amount"]) for i in out["fee_plan"]["installments"]]
        self.assertEqual(rows[0], ("2026-08-15", 17800.0))
        self.assertEqual([a for _, a in rows[1:]], [3600.0] * 7)
        self.assertEqual(out["fee_plan"]["monthly_amount"], 3600.0)
        self.assertEqual(out["fee_summary"]["balance"], 14400.0)  # Dec, Jan, Feb, Mar
        # Re-saving without the amount keeps it.
        again = self.client.post(f"/api/students/{child['id']}/fee-plan", json={"agreed_fee": 43000}).json()
        self.assertEqual(again["fee_plan"]["installments"][1]["amount"], 3600.0)

    def test_thaswika_later_start_is_kept_and_month_end_rule(self):
        from app.services.fees import allocate, build_fee_plan, summarise
        from app.utils import encode_dates
        # Joined 27 Jun; pays 4,000 a month for Jul-Mar = 36,000.
        child = self.enrol(admission_date="2026-06-27", agreed_fee=41739.13)
        row = self.db.students.rows[-1]
        row["fee_plan"] = encode_dates(build_fee_plan(
            row["fee_plan"]["items"], "2026-27", agreed_total=36000, start_on=date(2026, 7, 1),
            payment_schedule="monthly", monthly_amount=4000))
        self.pay(child["id"], 5 * 4000)
        # Re-saving the agreement keeps the July start and the fixed amount.
        out = self.client.post(f"/api/students/{child['id']}/fee-plan", json={"agreed_fee": 36000}).json()
        rows = out["fee_plan"]["installments"]
        self.assertEqual((rows[0]["due_date"], len(rows), {r["amount"] for r in rows}), ("2026-07-01", 9, {4000.0}))
        plan = row["fee_plan"] = encode_dates(build_fee_plan(
            row["fee_plan"]["items"], "2026-27", agreed_total=36000, start_on=date(2026, 7, 1),
            payment_schedule="monthly", monthly_amount=4000))
        # December is due during December and overdue from 1 January.
        from app.services import fees
        original = fees.date
        try:
            def fixed(day):
                return type("Today", (date,), {"today": classmethod(lambda cls: day)})

            for today, overdue in [(date(2026, 12, 3), 0.0), (date(2026, 12, 31), 0.0), (date(2027, 1, 1), 4000.0),
                                   (date(2027, 2, 1), 8000.0)]:
                fees.date = fixed(today)
                self.assertEqual(summarise(plan, 20000)["overdue_amount"], overdue, today)
        finally:
            fees.date = original
        # Instalment plans keep the usual rule: overdue the day after the due date.
        three = build_fee_plan([], "2026-27", agreed_total=30000, payment_schedule="installments_3")
        self.assertEqual([r["status"] for r in allocate(three["installments"], 0, today=date(2026, 8, 2))],
                         ["overdue", "overdue", "due"])

    def test_amount_that_does_not_fit_is_rejected(self):
        child = self.enrol(admission_date="2026-08-15", agreed_fee=20000)
        r = self.client.post(f"/api/students/{child['id']}/fee-plan", json={
            "agreed_fee": 20000, "payment_schedule": "monthly", "monthly_amount": 3600})
        self.assertEqual(r.status_code, 422)


class _Collection(Collection):
    """Adds the update operators the month-by-month endpoints use."""

    async def find_one_and_update(self, query, update, **kwargs):
        from tests.test_expenses import matches
        for row in self.rows:
            if not matches(row, query):
                continue
            for key, value in update.get("$set", {}).items():
                target, *path = key.split(".")
                if path:
                    row.setdefault(target, {})[path[0]] = value
                else:
                    row[key] = value
            for key, value in update.get("$addToSet", {}).items():
                target, field = key.split(".")
                items = row[target].setdefault(field, [])
                if value not in items:
                    items.append(value)
            for key, value in update.get("$pull", {}).items():
                target, field = key.split(".")
                row[target][field] = [v for v in row[target].get(field, []) if v != value]
            return __import__("copy").deepcopy(row)


class FixedDate(date):
    @classmethod
    def today(cls):
        return date(2026, 12, 3)


class MonthByMonthTests(PaymentTypeTests):
    """Daycare charged one month at a time; today is fixed at 3 Dec 2026."""

    def setUp(self):
        super().setUp()
        self.db.students = _Collection()
        self.daycare_id = ObjectId()
        self.db.classrooms.rows.append(dict(_id=self.daycare_id, name="Daycare", academic_year="2026-27",
                                            fee_components=[]))
        from app.services import fees
        self._real_date = fees.date
        fees.date = FixedDate

    def tearDown(self):
        from app.services import fees
        fees.date = self._real_date
        super().tearDown()

    def enrol_daycare(self, **extra):
        body = {**STUDENT, "classroom_id": str(self.daycare_id), "admission_no": f"D{ObjectId()}",
                "admission_date": "2026-08-01", "payment_schedule": "month_to_month",
                "monthly_amount": 2100, **extra}
        response = self.client.post("/api/students", json=body)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def get(self, child):
        response = self.client.get(f"/api/students/{child['id']}")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_only_started_months_are_charged(self):
        child = self.enrol_daycare()
        self.assertEqual(child["payment_type_label"], "Month by month")
        self.assertEqual(child["fee_summary"]["net_payable"], 5 * 2100.0)  # Aug..Dec
        self.pay(child["id"], 4 * 2100)
        out = self.get(child)
        self.assertEqual(out["fee_summary"]["balance"], 2100.0)
        self.assertEqual(out["fee_summary"]["next_due_date"], "2026-12-01")
        self.pay(child["id"], 2100)
        out = self.get(child)
        self.assertEqual((out["fee_summary"]["balance"], out["fee_summary"]["overdue_amount"]), (0.0, 0.0))
        # January is shown as coming up, but is not owed and not in the total.
        self.assertEqual((out["fee_summary"]["next_due_date"], out["fee_summary"]["net_payable"]),
                         ("2027-01-01", 10500.0))

    def test_not_attending_month_is_not_charged(self):
        child = self.enrol_daycare()
        r = self.client.post(f"/api/students/{child['id']}/billing-months",
                             json={"month": "2026-10", "attending": False})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["fee_summary"]["net_payable"], 4 * 2100.0)
        self.assertEqual(r.json()["fee_plan"]["skipped_months"], ["2026-10"])
        r = self.client.post(f"/api/students/{child['id']}/billing-months",
                             json={"month": "2026-10", "attending": True})
        self.assertEqual(r.json()["fee_summary"]["net_payable"], 5 * 2100.0)

    def test_stopping_and_leaving_end_billing(self):
        child = self.enrol_daycare()
        r = self.client.post(f"/api/students/{child['id']}/billing-end", json={"end_month": "2026-09"})
        self.assertEqual(r.json()["fee_summary"]["net_payable"], 2 * 2100.0)
        self.pay(child["id"], 2 * 2100)
        self.assertIsNone(self.get(child)["fee_summary"]["next_due_date"])  # nothing after September
        self.client.post(f"/api/students/{child['id']}/billing-end", json={"end_month": None})
        r = self.client.patch(f"/api/students/{child['id']}", json={"status": "inactive"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["fee_plan"]["billing_end"], "2026-12")

    def test_rate_change_applies_from_this_month(self):
        child = self.enrol_daycare()
        r = self.client.post(f"/api/students/{child['id']}/fee-plan",
                             json={"payment_schedule": "month_to_month", "monthly_amount": 3000})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["fee_summary"]["net_payable"], 4 * 2100.0 + 3000.0)  # Aug-Nov old, Dec new

    def test_switching_existing_plan_keeps_payments(self):
        child = self.enrol(admission_date="2026-12-02", agreed_fee=12000, payment_schedule="monthly")
        self.pay(child["id"], 3000)
        r = self.client.post(f"/api/students/{child['id']}/fee-plan",
                             json={"payment_schedule": "month_to_month", "monthly_amount": 3000})
        out = r.json()
        self.assertEqual((out["fee_summary"]["net_payable"], out["fee_summary"]["total_paid"],
                          out["fee_summary"]["balance"]), (3000.0, 3000.0, 0.0))
        self.assertEqual(out["fee_summary"]["next_due_date"], "2027-01-01")

    def test_month_by_month_needs_an_amount(self):
        body = {**STUDENT, "classroom_id": str(self.daycare_id), "admission_no": "DX",
                "payment_schedule": "month_to_month"}
        self.assertEqual(self.client.post("/api/students", json=body).status_code, 422)

    def test_billing_endpoints_refuse_other_plans(self):
        child = self.enrol(admission_date="2026-06-01", agreed_fee=40000, payment_schedule="installments_3")
        r = self.client.post(f"/api/students/{child['id']}/billing-months",
                             json={"month": "2026-10", "attending": False})
        self.assertEqual(r.status_code, 409)


if __name__ == "__main__":
    unittest.main()
