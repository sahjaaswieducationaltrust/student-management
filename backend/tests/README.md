# Tests

Plain scripts — no pytest needed. Run them from the `backend` folder with the
virtualenv's Python.

```powershell
cd backend
.\.venv\Scripts\python.exe tests\test_fee_logic.py   # offline, no database
.\.venv\Scripts\python.exe tests\test_e2e_core.py    # needs a database
.\.venv\Scripts\python.exe tests\test_e2e_fees.py    # needs a database
```

Each exits `0` on success and prints a per-check `OK` / `FAIL` line.

| File | Covers |
| --- | --- |
| `test_fee_logic.py` | Fee plan generation, instalment scheduling, concession spreading, payment allocation, amount-in-words, receipt PDF rendering, OpenAPI route registration. No database required. |
| `test_expenses.py` | Offline finance API checks: agreed fees (including daycare once), additional income create/edit/receive/cancel, payroll allowances and partial payments, annual versus filtered totals, backdates, validation, roles and pagination. Uses an in-memory database substitute and Starlette's test client (`httpx2` on the installed version; older versions use `httpx`). Run `.\.venv\Scripts\python.exe tests\test_expenses.py`. |
| `test_salary_autopay.py` | Offline checks: salaries posted as paid once the 1st has passed (from `SALARY_AUTOPAY_FROM`), joining dates, months with any manual/cancelled entry left alone, no double posting, chronological advance recoveries, advance recovery months and top-ups (re-spread, idempotency, date and role guards). |
| `test_advances.py` | Offline advance API checks: five installments, rounding, rollover, partial salaries, multiple advances, skipped months, idempotency, cancellation, role checks and unchanged salary expense totals. |
| `test_advances_mongo.py` | Real MongoDB transaction test in a unique `advance_test_*` temporary database: simultaneous salary saves apply one deduction, and cancellation restores the balance. Drops only its own temporary database afterward; requires Atlas or a replica set. |
| `test_e2e_core.py` | Login, roles, classes, enrolment, payments, receipts + PDF, cancellation, attendance, dashboard, reports, validation guard rails. |
| `test_e2e_fees.py` | Negotiated fee agreement (below / above standard), first instalment collected at enrolment, dues filters and totals, re-negotiating a fee after payments exist. |
| `test_payment_types.py` | Offline API checks (in-memory database): enrolling a mid-term joiner on 2 instalments, older plans keeping the class schedule, switching to monthly without changing the total or payments, re-dating on an admission-date correction, and month-by-month (daycare) billing: only started months charged, not-attending months, stopping or leaving, rate changes. Run `.\.venv\Scripts\python.exe -m unittest tests.test_payment_types`. |

## Safety

Frontend finance smoke test (mocked APIs, no school database): from `frontend`,
run `npm run build` followed by `node tests/expenses-smoke.mjs`. This checks the
agreed-fee forecast, additional income entry/edit/cancellation, backdated and
planned expenses, salary payment replacement, and mobile layout.
Run `node tests/salary-advances-smoke.mjs` after the build to check advance
entry, schedule preview, gross/deduction/net salary payout and remaining balance
in the browser using mocked APIs.

The two end-to-end scripts set `MONGODB_DB=preschool_e2e_temp` before importing
the app, so they run against a **throwaway database on your configured cluster**
and drop it when they finish. Your real `preschool` data is never touched.

If a run crashes part-way the temp database can survive; the next run starts from
whatever was left, which shows up as doubled counts. Drop it manually if that
happens:

```powershell
.\.venv\Scripts\python.exe -c "import asyncio; from pymongo import AsyncMongoClient; from app.config import settings; asyncio.run(AsyncMongoClient(settings.mongodb_uri).drop_database('preschool_e2e_temp'))"
```

`test_e2e_core.py` also needs `httpx` (`pip install httpx`), which is not in
`requirements.txt` because the app itself does not need it.
