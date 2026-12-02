// Mocked browser workflow for month-by-month daycare and advance recovery edits.
// Build first; never accesses the school database.
import { chromium } from 'playwright'
import { readFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import assert from 'node:assert/strict'

const SHOTS = process.env.SMOKE_SHOTS // optional folder for screenshots
const browser = await chromium.launch({ headless: true })
try {
  const page = await browser.newPage({ locale: 'en-US', viewport: { width: 1280, height: 900 } })
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  await page.addInitScript(() => localStorage.setItem('preschool.token', 'test'))

  const thisMonth = new Date().toISOString().slice(0, 7)
  let skipped = [], end = null
  const posts = []
  const child = () => ({
    id: 'kid1', admission_no: 'HKB1', first_name: 'Samarth', full_name: 'Samarth Test', gender: 'male',
    date_of_birth: '2023-01-01', admission_date: '2026-08-01', status: 'active', guardian: { primary_phone: '9' },
    medical: {}, daycare: { enrolled: true, hours_per_day: 3, rate_per_hour: 1000, monthly_fee: 3000 },
    classroom_id: 'dc', classroom_name: 'Daycare', fee_category: 'regular', payment_type_label: 'Month by month',
    admission_type: 'midterm', admission_label: 'Mid-term · Aug 2026',
    fee_plan: { academic_year: '2026-27', payment_schedule: 'month_to_month', monthly_amount: 3000,
      billing_start: '2026-08-01', skipped_months: skipped, billing_end: end, installments: [], net_payable: 0 },
    fee_summary: { net_payable: 0, total_paid: 0, balance: 0, overdue_amount: 0 },
  })
  const loans = [
    { id: 'a1', employee_key: 'staff:1', payee: 'Deepa', amount: 10000, issued_on: '2026-09-02', mode: 'upi', reference: '', status: 'recovering', recovered: 0, outstanding: 10000,
      schedule: ['2026-10', '2026-11', '2026-12', '2027-01', '2027-02'].map(month => ({ month, amount: 2000, recovered: 0, remaining: 2000 })) },
    { id: 'a2', employee_key: 'staff:1', payee: 'Deepa', amount: 3500, issued_on: '2026-10-07', mode: 'upi', reference: '', status: 'recovering', recovered: 0, outstanding: 3500,
      schedule: ['2026-11', '2026-12', '2027-01', '2027-02', '2027-03'].map(month => ({ month, amount: 700, recovered: 0, remaining: 700 })) },
  ]

  await page.route('http://dc.test/**', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname
    if (!path.startsWith('/api/')) {
      const file = path.startsWith('/assets/') ? path.slice(1) : 'index.html'
      return route.fulfill({ body: await readFile(resolve('dist', file)), contentType: file.endsWith('.js') ? 'text/javascript' : file.endsWith('.css') ? 'text/css' : 'text/html' })
    }
    let data
    if (path === '/api/auth/me') data = { id: 'admin', name: 'Admin', role: 'admin' }
    else if (path === '/api/settings') data = { school_name: 'Test School', academic_year: '2026-27', currency_symbol: '₹' }
    else if (path === '/api/students/kid1') data = child()
    else if (path === '/api/students/kid1/billing-months') {
      const { month, attending } = request.postDataJSON()
      skipped = attending ? skipped.filter(m => m !== month) : [...skipped, month]
      posts.push(['month', month, attending]); data = child()
    } else if (path === '/api/students/kid1/billing-end') {
      end = request.postDataJSON().end_month; posts.push(['end', end]); data = child()
    } else if (path === '/api/fees/ledger/kid1') {
      data = { student_id: 'kid1', student_name: 'Samarth', admission_no: 'HKB1', academic_year: '2026-27', net_payable: 0, total_paid: 0, balance: 0, installments: [], payments: [] }
    } else if (path.startsWith('/api/attendance/student/')) data = { records: [], summary: {} }
    else if (path === '/api/classrooms') data = []
    else if (path === '/api/salary-advances' && request.method() === 'GET') data = { items: loans, total_advanced: 13500, total_recovered: 0, total_outstanding: 13500 }
    else if (path === '/api/expenses/payroll') data = [{ employee_key: 'staff:1', payee: 'Deepa', kind: 'staff', salary: 6500 }]
    else if (path === '/api/salary-advances/a2/top-up') { posts.push(['topup', request.postDataJSON()]); data = loans[1] }
    else data = {}
    return route.fulfill({ json: data })
  })

  // --- child page: months panel
  await page.goto('http://dc.test/students/kid1')
  await page.getByText('Months charged').waitFor()
  const rows = page.locator('tr', { hasText: 'Oct 2026' })
  await rows.getByRole('button', { name: 'Not attending' }).click()
  await page.waitForFunction(() => [...document.querySelectorAll('tr')].some(r => r.textContent.includes('Oct 2026') && r.textContent.includes('Not attending') && r.textContent.includes('Attending')))
  assert.deepEqual(posts[0], ['month', '2026-10', false])
  const stopRow = page.locator('tr', { hasText: `${['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][Number(thisMonth.slice(5)) - 1]} ${thisMonth.slice(0, 4)}` })
  await stopRow.getByRole('button', { name: 'Stop after this' }).click()
  await page.getByRole('button', { name: 'Resume billing' }).waitFor()
  assert.deepEqual(posts[1], ['end', thisMonth])
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/daycare-months.png`, fullPage: true })

  // --- fee agreement dialog: monthly amount instead of a total
  await page.getByRole('button', { name: 'Edit fee agreement' }).click()
  await page.getByLabel('Monthly fee').waitFor()
  assert.equal(await page.getByLabel('Monthly fee').inputValue(), '3000')
  assert.equal(await page.getByText('Total fee agreed with parents').count(), 0)
  await page.keyboard.press('Escape')

  // --- advances: queue the second advance after the first at 2,000/month
  await page.goto('http://dc.test/salary-advances')
  await page.locator('tr', { hasText: '₹3,500.00' }).getByRole('button', { name: 'Edit / Top up' }).click()
  assert.equal(await page.getByLabel('Recovery start month').inputValue(), '2027-03')
  await page.getByLabel('Recovery per month').fill('2000')
  await page.getByText('2027-03: ₹2,000.00').waitFor()
  await page.getByText('2027-04: ₹1,500.00').waitFor()
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/advance-edit.png`, fullPage: true })
  await page.getByRole('button', { name: 'Save recovery' }).click()
  await page.waitForFunction(() => !document.querySelector('[aria-label="Recovery per month"]'))
  const body = posts.find(p => p[0] === 'topup')[1]
  assert.equal(body.start_month, '2027-03')
  assert.equal(Number(body.monthly_amount), 2000)
  assert.equal(Number(body.amount), 0)

  // --- mobile: no horizontal page scroll
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('http://dc.test/students/kid1')
  await page.getByText('Months charged').waitFor()
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  assert.ok(overflow <= 1, `page scrolls sideways on mobile by ${overflow}px`)

  assert.deepEqual(errors, [])
  console.log('PASS: daycare months (not attending, stop, resume), monthly fee dialog, advance fixed-amount queueing, mobile layout.')
} finally {
  await browser.close()
}
