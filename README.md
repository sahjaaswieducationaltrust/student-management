# Hello Kids — School Management System

Manage children, teachers, classes, fee plans, receipts and attendance for a
**Hello Kids franchise preschool**.

Branding (logo, `#0054A5` blue / `#B3D648` lime palette, tagline and the
Pre-Nursery → UKG programme names) follows the franchise brand from
<https://www.hellokids.co.in>. Your branch's own name, address, phone and email
live in `backend/.env` and print on every fee receipt — **set them before you
issue receipts to parents**, since the defaults are placeholders.

To use different artwork, drop your file into `backend/app/assets/` and
`frontend/public/`, then point `SCHOOL_LOGO` at it in `backend/.env`.

- **Frontend** — React 19 + Vite + React Router (plain CSS, no UI framework)
- **Backend** — FastAPI (Python) with JWT auth
- **Database** — MongoDB (async driver, `pymongo.AsyncMongoClient`)
- **Receipts** — on-screen printable receipt **and** a downloadable A4 PDF (ReportLab)

---

## What it does

| Area | Features |
| --- | --- |
| **Children** | Enrolment with auto admission number, parents/guardian details, health & allergy notes, transport, photo-free profile cards, search + filters, per-child fee ledger |
| **Teachers** | Staff records with auto employee number, qualification, subjects, joining date, salary, payroll total, class assignment |
| **Non-teaching staff** | Front office, ayahs & helpers, kitchen, housekeeping, drivers and security — department, designation, duties, emergency contact, joining date, salary and payroll total, with department and status filters |
| **Classes** | Hello Kids programmes (Pre-Nursery/Play Group, Nursery/Montessori-1, LKG/Montessori-2, UKG/Montessori-3, Daycare, Activity Club) with room, capacity, class teacher and their **own fee structure** |
| **Fees** | Per-class fee components (one-time / monthly / quarterly / per-term / annual), **admin-negotiated agreed fee per child**, automatic instalment schedule with due dates, concessions spread proportionally over the year, **payment type per child** (full / 2 / 3 / 4 instalments / monthly) spread from the admission date to March, so mid-term joiners are never billed for months before they joined; **month by month** for daycare — only months that have started and the child attends are charged (mark a month *Not attending*, or stop billing), with no yearly total |
| **Dues tracking** | Total fee / paid / balance / next due on every row of the children list, a totals bar across the whole filter, and filters for *pending*, *overdue* and *fully paid*; *Admission* (start of year / mid-term) and *Payment type* columns |
| **Payments** | Collect cash / UPI / card / cheque / bank transfer, auto-allocated to the earliest unpaid instalment, running balance, receipt cancellation with reason (admin only) |
| **Receipts** | Sequential receipt numbers (`RCP/2026-27/00001`), amount in words (Indian numbering), print view and PDF download |
| **Attendance** | Daily class roll call (present / absent / late / holiday), per-child attendance % over 30 days |
| **Reports** | Collection by month / mode / class, outstanding & overdue dues, CSV export |
| **Expenses & profit** | Paid salaries with salary month and recipient, activities, functions, goods/items, rent, utilities and other expenses; salaries **recorded as paid automatically on the 1st** of each month (advance recoveries included), month-by-month ledger view, edit entries, admin cancellation with reason, date/category filters, monthly fee income, expenses and net profit/loss |
| **Additional income** | Daycare outside existing agreements, special classes, tuition, karate and other charges; received/expected status, backdated entries, academic-year totals, edits and admin cancellation |
| **Users** | Admin / staff / teacher roles, password change, account enable-disable |

---

## Prerequisites

| Tool | Version | Notes |
| --- | --- | --- |
| Python | 3.11+ | 3.14 works (needs `pydantic>=2.12`, already pinned) |
| Node.js | 20+ | tested on 24 |
| MongoDB | 6.0+ | **not currently installed on this machine** — see below |

### Getting MongoDB

**A. MongoDB Atlas — free, nothing to install**

1. Create a free **M0** cluster at <https://www.mongodb.com/cloud/atlas>.
2. **Database Access** → add a database user, note the username and password.
3. **Network Access** → add your current IP to the IP Access List.
   (For a quick trial you can allow `0.0.0.0/0`, but don't leave that on.)
4. **Connect → Drivers → Python** → copy the connection string into
   `backend/.env`:

   ```env
   MONGODB_URI=mongodb+srv://USER:PASSWORD@cluster0.xxxxx.mongodb.net/?retryWrites=true&w=majority
   MONGODB_DB=preschool
   ```

   Replace `<password>` with the real password. **If it contains any of
   `@ : / ? # [ ] %`, URL-encode it** — e.g. `p@ss` becomes `p%40ss`. This is by
   far the most common Atlas setup mistake.

5. Confirm it works before starting the API:

   ```powershell
   cd backend
   .\.venv\Scripts\python.exe -m app.check_db
   ```

   It prints `CONNECTED` plus the collection counts, or an exact diagnosis
   (wrong password / IP not allow-listed / cluster paused / malformed URI).

**B. Or install MongoDB locally (Windows)**

```powershell
winget install MongoDB.Server
```

It runs as a Windows service on `mongodb://localhost:27017`, which is the
built-in default — no `.env` change needed.

> Free Atlas clusters pause after a period of inactivity. If the app suddenly
> can't connect, open the Atlas dashboard and resume the cluster.

---

## Setup

### 1. Backend

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env      # set MONGODB_URI and change JWT_SECRET
.\.venv\Scripts\python.exe -m app.check_db          # confirm the database is reachable
.\.venv\Scripts\python.exe -m app.init_db           # create collections, indexes and the admin
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

`init_db` is optional — the API creates the same collections and indexes on
startup — but it lets you set the database up (and confirm it) without starting
the server. It is safe to re-run.

The API runs at <http://127.0.0.1:8000>, interactive docs at
<http://127.0.0.1:8000/docs>.

On the very first start the backend creates the admin account from `.env`
(`ADMIN_EMAIL` / `ADMIN_PASSWORD`, default `admin@school.com` / `admin123`).

**Optional — load realistic demo data** (4 classes, 5 teachers, 7 non-teaching
staff, ~25 children with fee plans, receipts and two weeks of attendance):

```powershell
cd backend
.\.venv\Scripts\python.exe -m app.seed          # add demo data
.\.venv\Scripts\python.exe -m app.seed --reset  # wipe everything first, then seed
```

### 2. Frontend

```powershell
cd frontend
npm install
npm run dev
```

Open <http://localhost:5173> and sign in. The Vite dev server proxies `/api` to
`http://127.0.0.1:8000`, so there are no CORS issues in development.

### Shortcut

From the project root, in two terminals:

```powershell
.\start-backend.ps1
.\start-frontend.ps1
```

---

## Tracking expenses and profit

Open **Finance → Expenses**, select **Add expense**, and enter the category,
amount, payment date, recipient and description. Salary entries also require
the salary month; select the employee and record their payment when it is paid. You can add
bill/transaction references and notes for purchases or events.
For payments from the school to the franchise, choose **Student Kit (uniforms & books)**
to record the combined kit cost, or **Franchise marketing fee** for marketing charges.
Enter the franchise as the recipient. Use **Planned / future expense** for an amount
still owed, then edit that same entry to **Paid** with the actual payment date when
settled. Both categories appear in filters and expense/profit totals.
Use today's date for daily expenses or any previous payment date for backdated
entries. **Today**, **This month**, and **Academic year** filter the ledger;
the From/To fields also accept any earlier date range.
Dates throughout the app display **DD/MM/YYYY**, including selected calendar
dates. Type `15062026` or `15/06/2026`, or use the calendar button. Dates are
still sent to the API as `2026-06-15`; impossible dates and disallowed future
payment dates are rejected.

Saving an expense immediately refreshes the ledger and totals. Admin and staff
can add/edit expenses; admins can cancel an incorrect entry with a reason.
Cancelled entries remain available using **Show cancelled** and do not count
towards paid expenses. Cancelling a salary payment restores the remaining salary
allowance, because the salary is still budgeted until a replacement payment is recorded.

Saved salaries for active teaching and non-teaching staff automatically contribute
monthly allowances from **1 June through 31 May**, starting in each employee's
joining month (a full month's salary, without proration). These are calculated
from current profile salaries, not persisted payment records. Changing a profile's
salary or active status recalculates its unpaid allowances, including earlier months.
Paid entries remain unchanged. **Record payment** on an allowance links the employee
and salary month; full or partial recorded amounts replace the matching allowance
instead of adding it twice. Existing name-only salary entries are matched only when
the recipient name uniquely identifies an active employee.

For confirmed salary history, `python -m app.record_salary_history --through
YYYY-MM-DD --plan-file tests/_output/salary-history.json` (from `backend`) writes
a local preview without changing the database. After the cutoff and amounts
are confirmed, repeat with `--apply` to persist the reviewed entries as paid.
The operation refuses a changed/missing preview and avoids duplicate imports.
Imported dates use the scheduled month/start date, with a note to update any
different actual payment date. Future allowances stay planned; passing time
alone never marks a salary as paid.

Choose **Planned / future expense** to enter future activities, functions, purchases
or other costs. Paid and planned totals are shown separately and both contribute
to total expenses. Allowances are not claims that salary was actually paid.

**Expenses** and **Reports** show an academic-year forecast for **June 2026–May 2027**:

- **Agreed fee income** is the sum of active students' negotiated net fees, using
  exactly the same calculation as the dashboard's **Expected** amount. Daycare
  and other components already included in the fee agreement are included once.
- **Total income = agreed fee income + additional income** for the academic year.
- **Projected net profit/loss = total income − paid and planned expenses** for
  the academic year. This includes fees still to be collected.

Fee collections appear separately as payments against the agreed fees; they are
not added again to total income. Their academic-year total includes advance
receipts tagged to the year, even if collected before June. Legacy receipts
without a year tag count by collection date inside the year.

Date filters affect the ledger and monthly activity table, while the annual
income/expense/profit forecast keeps the whole year. This avoids comparing a full
year's agreed fees with only a day's expenses. Monthly activity shows fee collections,
additional income, expenses and the planned portion; annual agreed fees are not
arbitrarily split into months. The category filter affects only the expense ledger.
A salary for January paid in February counts in February's activity and reduces
January's remaining allowance.

Open **Finance → Additional Income** to add tuition, karate, special classes,
extra daycare or other charges **outside existing student fee agreements**.
Enter the amount, date, academic year and student/payer. Choose **Expected** for
an agreed extra charge not received yet, or **Received** when paid. Both count
in the forecast; edit the same entry when payment arrives to avoid a duplicate.
Entries can be backdated; expected entries can use future dates. Admin/staff
can add or edit entries, and admins can cancel mistakes with a reason. Cancelled
income stays in the ledger and is excluded from totals. These entries do not
create student fee receipts or change their existing fee agreements.

Expense API: `GET/POST /api/expenses`, `PUT /api/expenses/{id}`,
`POST /api/expenses/{id}/cancel`, `GET /api/expenses/summary`, and
`GET /api/expenses/payroll`.

Additional income API: `GET/POST /api/income`, `PUT /api/income/{id}`,
and `POST /api/income/{id}/cancel`.

## Salary advances and monthly recovery

Open **Finance → Salary Advances → Record advance**, select a teaching or
non-teaching employee, and enter the amount already given, date, payment mode
and optional reference/notes. The employee must be active with a saved salary.

Recovery is in **equal monthly parts over 5 salaries** by default (choose 1–12
under *Recover over*), with no interest, starting the month after the advance
date. For example, ₹5,000 given in September creates ₹1,000 installments for
October, November, December, January and February. The final installment
absorbs any rounding difference. Schedules continue across academic-year
boundaries.

**Edit / Top up** on an open advance changes how it is recovered and can add
more money given to the same employee. Recover either a **fixed amount per
month** (the last month takes what is left) or in a number of equal months,
from a **start month** that defaults to after the employee's other open advance
finishes — so a second advance queues behind the first instead of stacking
deductions. What was already recovered stays in the history; everything still
owed (including any missed month) is spread from the start month. A top-up of 0
only changes the recovery.

### Salaries are recorded as paid on the 1st

Salaries are paid on the 1st of each month, so once a month has started each
active employee's salary for it is recorded as **paid automatically** (dated the
1st, or the joining date for someone who joins mid-month), including any advance
recovery that is due. This happens the first time anyone opens the dashboard,
Expenses or Salary Advances after the 1st. It starts from `SALARY_AUTOPAY_FROM`
(default `2026-09`; set it empty to switch the feature off) and:

- leaves alone any month that already has a salary entry for that employee —
  paid, planned, partial or cancelled — so hand-entered amounts are never doubled;
- uses the employee's current saved salary for a full month;
- never posts the same salary twice (unique `auto_salary_key`); cancelling an
  automatic entry (e.g. unpaid leave) does not bring it back — record the
  actual amount by hand instead.

When recording a salary in **Expenses**, select the employee and salary month
and enter the **gross salary amount**. The payout preview shows the recovery
and net amount to pay. For a ₹10,000 salary and ₹1,000 recovery, pay ₹9,000;
saving the paid entry reduces the advance balance by ₹1,000. Partial salaries
are supported: deductions never exceed the gross amount being settled, and
any unpaid installment amount carries forward. Multiple advances are recovered
oldest first. A planned salary only previews recovery; it never changes the
actual outstanding balance.

The advance register shows amounts paid out, recovered and outstanding, plus
each installment's progress. Advances are tracked separately from expense
totals; the full gross salary remains the salary expense, and its net cash
payout is shown separately. This avoids counting the advance and salary twice.

Admin/staff can record advances. Admins can cancel an incorrect advance only
before any recovery has been posted. Salary entries with recoveries are corrected
by cancelling and re-recording, so the history is retained; cancellation restores
the advance balance. Backdated advances cannot overlap an already posted salary
recovery period. The salary-history import refuses overlapping advance periods
so those payments can be recorded with the proper deductions through Expenses.

Linked salary postings and advance changes use **MongoDB transactions** and a
per-employee revision to prevent simultaneous requests from recovering the same
installment twice. Use MongoDB Atlas (the current setup) or a replica set;
standalone local MongoDB needs replica-set configuration for these operations.
If another payment changes a preview before saving, the app refreshes the
deduction and asks you to review it again.

API: `GET/POST /api/salary-advances`,
`POST /api/salary-advances/salary-preview`, and
`POST /api/salary-advances/{id}/cancel`.

## How the fee logic works

This is the part worth understanding before you change anything.

The short version: **the class sets the standard fee, the admin sets the agreed
fee, and the schedule follows the agreed fee.**

1. **A class owns a fee structure** — a list of components, each with an amount
   and a frequency:

   | Frequency | Charged | Instalment months (session starts April) |
   | --- | --- | --- |
   | `one_time` | 1× | April |
   | `annual` | 1× | April |
   | `term` | 3× | April, August, December |
   | `quarterly` | 4× | April, July, October, January |
   | `monthly` | 12× | every month |

   The amount is **per occurrence**, so "Tuition Fee ₹4,200 monthly" means
   ₹50,400 across the year.

2. **Selecting a class on the enrolment form loads that class's total** into the
   *Total fee agreed with parents* box, along with a breakdown of the
   components. The admin overrides it with whatever was actually settled in the
   discussion with the parents. The form shows the difference live as a
   concession (agreed below standard) or as an amount above standard.

3. **Enrolling snapshots the plan** onto the child, with a dated **instalment
   schedule** scaled to the agreed total. The concession is spread
   proportionally over the whole year rather than dumped on month one, and
   instalments are rounded to whole rupees with the final row absorbing the
   remainder — so `sum(instalments) == agreed fee` exactly, always.

   The plan keeps `gross` (the class standard) alongside `agreed_total`, so you
   can always see what was given away and why (`discount_reason`).

   A child can also be enrolled with **no class at all** — just type an agreed
   fee and it becomes a single instalment.

4. **The first instalment can be collected on the enrolment form itself** — tick
   *Collect the first instalment now*, enter the amount and mode, and submitting
   enrols the child **and** issues the receipt in one step. The app then opens
   that receipt, ready to print or download. Later payments go through
   **Collect Fee** or the **Collect payment** button on the child's profile.

5. **A payment** is applied to the earliest unpaid instalment first, and the
   receipt lines are generated from that allocation ("Apr 2026 - Admission Fee,
   Tuition Fee"). Anything beyond the total payable is recorded as
   "Advance / Other".

6. **Instalment status** is derived, never stored: `paid`, `partial`,
   `overdue` (past its due date with a balance) or `due`.

7. **Changing a class's fee structure does not retroactively change existing
   children** — their snapshot stays put. Use **Edit fee agreement** on a
   child's profile to re-negotiate. Payments already recorded are never touched;
   the balance is simply recomputed against the new total. The app refuses to
   set an agreed fee below what has already been paid.

### Where to see dues

| Question | Where |
| --- | --- |
| What does this one child owe? | Child profile → *Fees & receipts* — full instalment schedule with paid / balance / status per row |
| Who owes money right now? | **Children** list — total fee, paid, balance and next due on every row, with a *Has pending dues* / *Overdue only* filter, plus a totals bar for the whole filter |
| What is outstanding across the school? | **Collect Fee** page → *Outstanding dues* table, and **Reports** → outstanding + overdue with CSV export |
| What came in this month? | **Dashboard** and **Reports** → collection by month / mode / class |

---

## Project layout

```
student-management/
├── backend/
│   ├── app/
│   │   ├── main.py              FastAPI app, CORS, startup, admin bootstrap
│   │   ├── config.py            settings from backend/.env
│   │   ├── db.py                Mongo connection + indexes
│   │   ├── deps.py              auth dependencies, role guards
│   │   ├── security.py          bcrypt hashing, JWT issue/verify
│   │   ├── schemas.py           all Pydantic request/response models
│   │   ├── utils.py             serialisation, date encoding, amount-in-words
│   │   ├── seed.py              demo data generator
│   │   ├── check_db.py          connection tester with setup diagnostics
│   │   ├── init_db.py           create collections, indexes and first admin
│   │   ├── routers/             auth, students, teachers, staff, classrooms,
│   │   │                        fees, attendance, dashboard
│   │   └── services/
│   │       ├── counters.py      atomic admission / employee / receipt numbers
│   │       ├── fees.py          fee plan, instalments, allocation, ledger
│   │       ├── payments.py      receipt creation shared by enrolment + counter
│   │       └── receipt_pdf.py   A4 receipt PDF
│   ├── tests/                   runnable test scripts — see tests/README.md
│   ├── requirements.txt
│   └── .env.example
└── frontend/
    ├── src/
    │   ├── pages/               Login, Dashboard, Students, StudentDetail,
    │   │                        Teachers, Staff, Classes, Fees, Receipts,
    │   │                        ReceiptView, Attendance, Reports, Users
    │   ├── components/          Layout, StudentForm, PaymentForm, Toast, ui
    │   ├── context/AuthContext.jsx
    │   └── lib/                 api.js (axios + JWT), format.js
    ├── vite.config.js           /api dev proxy
    └── package.json
```

---

## API reference (summary)

All routes except `/api/auth/login` need `Authorization: Bearer <token>`.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/auth/login` | sign in, returns JWT + user |
| GET | `/api/auth/me` | current user |
| POST | `/api/auth/change-password` | change own password |
| GET/POST/PATCH/DELETE | `/api/users` | user admin (admin only) |
| GET | `/api/dashboard` | headline stats, trends, recent activity |
| GET | `/api/settings` | school branding for headers and receipts |
| GET/POST/PATCH/DELETE | `/api/classrooms` | classes + fee structures |
| GET/POST/PATCH/DELETE | `/api/students` | children |
| POST | `/api/students/{id}/fee-plan` | (re)build the instalment schedule |
| GET/POST/PATCH/DELETE | `/api/teachers` | teaching staff |
| GET/POST/PATCH/DELETE | `/api/staff` | non-teaching staff |
| GET | `/api/staff/departments` | departments in use, for the filter |
| GET | `/api/fees/ledger/{student_id}` | payable / paid / balance + schedule |
| POST | `/api/fees/payments` | collect a payment, issues the receipt |
| GET | `/api/fees/payments` | receipt list with filters + totals |
| POST | `/api/fees/payments/{id}/cancel` | cancel a receipt (admin only) |
| GET | `/api/fees/receipts/{id}` | receipt data for the print view |
| GET | `/api/fees/receipts/{id}/pdf` | A4 PDF receipt |
| GET | `/api/fees/dues` | outstanding / overdue report |
| GET | `/api/fees/summary` | collection by month, mode and class |
| GET/POST | `/api/attendance` | daily roll-call sheet / bulk save |
| GET | `/api/attendance/student/{id}` | a child's attendance history |

---

## Roles

| Capability | Admin | Staff | Teacher |
| --- | :---: | :---: | :---: |
| View everything | ✅ | ✅ | ✅ |
| Add/edit children, teachers, classes | ✅ | ✅ | — |
| Collect fees & issue receipts | ✅ | ✅ | — |
| Save attendance | ✅ | ✅ | ✅ |
| Delete records, cancel receipts | ✅ | — | — |
| Manage user accounts | ✅ | — | — |

---

## Deploying to Azure

The app deploys as **one** Azure App Service. The GitHub Actions workflow builds
the React app, copies it into `backend/static`, and FastAPI serves both the API
and the UI from the same origin — so there is one resource to pay for, one URL,
and no CORS to configure. MongoDB stays on Atlas.

```
GitHub push to main
   -> Actions: npm ci && npm run build
   -> copy frontend/dist  ->  backend/static
   -> zip-deploy backend/  ->  Azure App Service (Linux, Python 3.12)
                                    |
                                    +-- MongoDB Atlas (unchanged)
```

### 1. Create the App Service

In the [Azure Portal](https://portal.azure.com) → **Create a resource** → **Web App**:

| Setting | Value |
| --- | --- |
| Resource Group | `hellokids-rg` (create new) |
| Name | `hellokids-school-management` (must be globally unique) |
| Publish | **Code** |
| Runtime stack | **Python 3.12** |
| Operating System | **Linux** |
| Region | **Central India** (closest to Bengaluru) |
| Pricing plan | **B1 Basic** (~₹1,100/month) or **F1 Free** to trial |

> F1 Free is fine for testing but sleeps when idle and is capped at 60 CPU
> minutes/day — too tight for daily front-desk use. B1 is the realistic choice.

If you pick a different name, update `AZURE_WEBAPP_NAME` in
[.github/workflows/azure-deploy.yml](.github/workflows/azure-deploy.yml).

### 2. Configure the app settings

App Service → **Settings → Environment variables → App settings**. Add each of
these (these are your secrets — they live here, never in the repo):

| Name | Value |
| --- | --- |
| `MONGODB_URI` | your Atlas connection string |
| `MONGODB_DB` | `preschool` |
| `JWT_SECRET` | the long random value from your local `backend/.env` |
| `SCHOOL_NAME` | `Hello Kids Preschool` |
| `SCHOOL_BRANCH` | `Bells` |
| `SCHOOL_TAGLINE` | `The Power of Early Childhood Education` |
| `SCHOOL_ADDRESS` | your branch address |
| `SCHOOL_PHONE` | `7760022267` |
| `SCHOOL_EMAIL` | `hellokidsbells1@gmail.com` |
| `ACADEMIC_YEAR` | `2026-27` |
| `ADMIN_EMAIL` / `ADMIN_PASSWORD` | only used if the database has no users yet |
| `SCM_DO_BUILD_DURING_DEPLOYMENT` | `true` — makes Azure run `pip install` |

Then **Settings → Configuration → General settings → Startup Command**:

```
gunicorn --bind=0.0.0.0:8000 --timeout 600 -k uvicorn.workers.UvicornWorker app.main:app
```

### 3. Let Atlas accept connections from Azure

Atlas → **Network Access**. App Service outbound IPs change, so either add the
App Service's outbound IP list (App Service → *Networking* → *Outbound
addresses*), or allow `0.0.0.0/0` and rely on the database username/password.
Nothing connects without the credentials, but the IP list is the tighter option.

### 4. Wire up the deployment

1. App Service → **Deployment Center** → *Manage publish profile* → **Download
   publish profile**.
2. GitHub repo → **Settings → Secrets and variables → Actions → New repository
   secret**, named `AZURE_WEBAPP_PUBLISH_PROFILE`, pasting the whole file.
3. Push to `main` (or run the workflow manually from the **Actions** tab).

The workflow builds, runs the offline test suite, and deploys. Your app is then
at `https://<app-name>.azurewebsites.net`.

### 5. First run

Visit the site and sign in. The API creates the admin account on first start if
the `users` collection is empty — but your Atlas database already has yours, so
sign in with your existing email and password.

### Troubleshooting

| Symptom | Cause |
| --- | --- |
| 500 on every page | `MONGODB_URI` missing or Atlas blocking the IP — check App Service → *Log stream* |
| UI loads but API 404s | Startup command not set, so Azure is running its default handler |
| "Application Error" | Build failed — set `SCM_DO_BUILD_DURING_DEPLOYMENT=true` |
| Login works locally, not on Azure | `JWT_SECRET` differs between the two; that is expected and fine |

---

## Before going live

1. Set a long random `JWT_SECRET` in `backend/.env`.
2. Change the default admin password (Users → Change my password).
3. **Set your branch details in `.env`** — `SCHOOL_BRANCH`, `SCHOOL_ADDRESS`,
   `SCHOOL_PHONE` and `SCHOOL_EMAIL` ship as `<< placeholder >>` text and are
   printed on every receipt a parent receives. Use your branch's contact
   details, not the franchise head office's.
4. Set `ACADEMIC_YEAR` and `SESSION_START_MONTH` for your session (default is
   April, the Indian academic year).
5. Restrict `CORS_ORIGINS` to your real frontend domain.
6. Build the frontend with `npm run build` and serve `frontend/dist` behind
   nginx/IIS, with `/api` reverse-proxied to uvicorn.
7. Turn on MongoDB authentication and schedule `mongodump` backups.
# Employee departures and salary history

In Teachers or Staff, edit the employee and enter **Relieving date (last working day)** when setting them inactive. For someone employed from June through August, use their actual August last working date. Automatic salary estimates cover the joining month through the relieving month; existing recorded expenses remain unchanged. The final month is a full monthly estimate, not an automatic prorated settlement.

To capture missing historical payments, open Expenses, select the historical dates, and use **Record payment**, or **Add expense** with the inactive employee selected. Enter the actual gross salary, salary month and payment date. Do not record an already saved payment again. Inactive records without a relieving date remain available for manual payments but generate no automatic salary estimates until their date is supplied. Any saved planned expenses remain in the ledger and should be reviewed separately. Outstanding salary advances remain outstanding until a recovery is recorded.

Rent expenses can specify a **Rent month**: April 2027 rent paid in May and May
2027 rent paid in June both belong to 2026-27 (1 June 2026 through 31 May 2027).
Rent month controls the year, monthly totals and ledger filtering (using its first
day); the payment date is retained. Existing rent entries without a rent month
continue to use payment date: edit them to set the correct rent month. Future
payments must remain Planned until paid. The extended year also includes May
salary allowances.
