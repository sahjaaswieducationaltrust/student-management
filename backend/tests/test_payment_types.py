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


if __name__ == "__main__":
    unittest.main()
