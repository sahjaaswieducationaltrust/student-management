// Mocked browser workflow. Build first; never accesses the school database.
import { chromium } from 'playwright'
import { readFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import assert from 'node:assert/strict'

const browser = await chromium.launch({ headless: true })
try {
  const page = await browser.newPage({ locale: 'en-US' })
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  await page.addInitScript(() => localStorage.setItem('preschool.token', 'test'))
  const key = 'staff:123456789012345678901234'
  let loans = [], payments = []
  const recovered = () => payments.filter(p => !p.cancelled).reduce((sum, p) => sum + p.advance_deduction, 0)
  await page.route('http://advance.test/**', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname
    if (!path.startsWith('/api/')) {
      const file = path.startsWith('/assets/') ? path.slice(1) : 'index.html'
      return route.fulfill({ body: await readFile(resolve('dist', file)), contentType: file.endsWith('.js') ? 'text/javascript' : file.endsWith('.css') ? 'text/css' : 'text/html' })
    }
    let data
    if (path === '/api/auth/me') data = { id: 'admin', name: 'Admin', role: 'admin' }
    else if (path === '/api/settings') data = { school_name: 'Test School', academic_year: '2026-27', currency_symbol: '₹' }
    else if (path === '/api/expenses/payroll') data = [{ employee_key: key, payee: 'Helper', kind: 'staff', salary: 10000 }]
    else if (path === '/api/salary-advances' && request.method() === 'POST') {
      data = { ...request.postDataJSON(), id: 'loan-1', payee: 'Helper', amount: Number(request.postDataJSON().amount), cancelled: false,
        schedule: ['2026-07', '2026-08', '2026-09', '2026-10', '2026-11'].map(month => ({ month, amount: 1000 })) }
      loans.push(data)
    } else if (path === '/api/salary-advances') {
      const items = loans.map(loan => ({ ...loan, recovered: recovered(), outstanding: loan.amount - recovered(), status: 'recovering',
        schedule: loan.schedule.map((row, i) => ({ ...row, recovered: i === 0 ? recovered() : 0, remaining: row.amount - (i === 0 ? recovered() : 0) })) }))
      data = { items, total_advanced: loans.reduce((sum, a) => sum + a.amount, 0), total_recovered: recovered(), total_outstanding: loans.reduce((sum, a) => sum + a.amount, 0) - recovered() }
    } else if (path === '/api/salary-advances/salary-preview') {
      const gross = Number(request.postDataJSON().amount)
      const deduction = loans.length ? Math.min(gross, 1000 - recovered()) : 0
      data = { gross, deduction, net_paid: gross - deduction, recoveries: [] }
    } else if (path === '/api/expenses' && request.method() === 'POST') {
      const body = request.postDataJSON()
      assert.equal(body.expected_advance_deduction, 1000)
      data = { ...body, id: 'salary-1', amount: Number(body.amount), advance_deduction: 1000, net_paid: Number(body.amount) - 1000,
        advance_recoveries: [{ advance_id: 'loan-1', amount: 1000 }], cancelled: false }
      payments.push(data)
    } else if (path === '/api/expenses') data = { items: payments, total: payments.length }
    else if (path === '/api/expenses/summary') data = { academic_year: '2026-27', agreed_fee_income: 200000, additional_income: 0,
      total_income: 200000, total_expenses: 110000, paid_expenses: payments.length * 10000, planned_expenses: 110000 - payments.length * 10000,
      net_profit: 90000, fees_collected: 20000, by_month: [], by_category: [], period_expenses: 110000 }
    else throw new Error(`Unexpected request ${path}`)
    await route.fulfill({ json: data })
  })
  await page.goto('http://advance.test/salary-advances')
  await page.getByRole('button', { name: '+ Record advance', exact: true }).click()
  await page.getByLabel('Advance employee', { exact: true }).selectOption(key)
  await page.getByLabel('Advance amount', { exact: true }).fill('5000')
  await page.getByLabel('Advance date', { exact: true }).fill('15/06/2026')
  await page.getByText('2026-07: ₹1,000.00', { exact: true }).waitFor()
  await page.getByRole('button', { name: 'Save advance', exact: true }).click()
  await page.locator('.stat').filter({ hasText: 'Outstanding advances' }).getByText('₹5,000.00', { exact: true }).waitFor()
  assert.equal(loans.length, 1)
  assert.equal(loans[0].issued_on, '2026-06-15')
  await page.getByRole('button', { name: 'Schedule', exact: true }).click()
  assert.equal(await page.getByRole('dialog').locator('tbody tr').count(), 5)
  await page.getByRole('button', { name: 'Close', exact: true }).click()
  await page.getByRole('link', { name: 'Record salary payments', exact: true }).click()
  await page.getByRole('button', { name: '+ Add expense', exact: true }).click()
  await page.getByLabel('Employee', { exact: true }).selectOption(key)
  await page.getByLabel('Salary month', { exact: true }).fill('2026-07')
  await page.getByLabel('Description', { exact: true }).fill('July salary')
  await page.getByText('Net to pay: ₹9,000.00', { exact: true }).waitFor()
  await page.getByRole('button', { name: 'Save expense', exact: true }).click()
  await page.getByText('July salary', { exact: true }).waitFor()
  await page.getByRole('link', { name: 'Salary advances', exact: true }).click()
  await page.locator('.stat').filter({ hasText: 'Outstanding advances' }).getByText('₹4,000.00', { exact: true }).waitFor()
  await page.locator('.stat').filter({ hasText: 'Recovered from salary' }).getByText('₹1,000.00', { exact: true }).waitFor()
  await page.setViewportSize({ width: 390, height: 844 })
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
  assert.deepEqual(errors, [])
  console.log('PASS: advance entry, five installments, salary deduction preview, net payout, updated outstanding balance, mobile layout.')
} finally { await browser.close() }
