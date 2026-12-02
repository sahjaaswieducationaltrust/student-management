// Run after npm run build: node tests/expenses-smoke.mjs
// All API responses are mocked; no school database is accessed.
import { chromium } from 'playwright'
import { readFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import assert from 'node:assert/strict'

const browser = await chromium.launch({ headless: true })
try {
  const page = await browser.newPage({ locale: 'en-US' })
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  await page.addInitScript(() => localStorage.setItem('preschool.token', 'test-token'))
  let entries = []
  let incomeEntries = []
  let payrollEnabled = false
  const employeeKey = 'teacher:123456789012345678901234'
  const allowance = () => payrollEnabled && !entries.some(e => !e.cancelled && e.employee_key === employeeKey)
    ? [{ id: 'automatic-salary', automatic: true, status: 'planned', employee_key: employeeKey, category: 'salary',
      salary_month: '2026-09', description: 'September salary allowance', payee: 'Teacher', amount: 1000,
      paid_on: '2026-09-01', mode: 'bank_transfer', reference: '', notes: '' }] : []
  const totals = () => {
    const active = [...entries.filter(e => !e.cancelled), ...allowance()]
    const expenses = active.reduce((sum, e) => sum + Number(e.amount), 0)
    const planned = active.filter(e => e.status === 'planned').reduce((sum, e) => sum + Number(e.amount), 0)
    const extra = incomeEntries.filter(e => !e.cancelled).reduce((sum, e) => sum + Number(e.amount), 0)
    return { total_income: 20000 + extra, agreed_fee_income: 20000, additional_income: extra, fees_collected: 2000,
      total_expenses: expenses, net_profit: 20000 + extra - expenses,
      paid_expenses: expenses - planned, planned_expenses: planned, academic_year: '2026-27',
      period_expenses: expenses, period_paid_expenses: expenses - planned, period_planned_expenses: planned,
      by_category: active.length ? [{ key: 'salary', amount: expenses }] : [],
      by_month: [{ month: '2026-09', collected: 2000, additional_income: extra, expenses, planned }] }
  }
  await page.route('http://expense.test/**', async route => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname
    if (path.startsWith('/api/')) {
      let data
      if (path === '/api/auth/me') data = { id: 'admin', name: 'Admin', role: 'admin' }
      else if (path === '/api/settings') data = { school_name: 'Test School', currency_symbol: '₹' }
      else if (path === '/api/expenses/summary') data = totals()
      else if (path === '/api/salary-advances/salary-preview') data = { gross: Number(request.postDataJSON().amount), deduction: 0, net_paid: Number(request.postDataJSON().amount), recoveries: [] }
      else if (path === '/api/expenses/payroll') data = payrollEnabled ? [{ employee_key: employeeKey, payee: 'Teacher', salary: 1000, kind: 'teacher' }] : []
      else if (path === '/api/fees/dues') data = []
      else if (path === '/api/fees/summary') data = { total_collected: 20000, total_receipts: 1, by_month: [], by_mode: [], by_class: [] }
      else if (path === '/api/expenses' && request.method() === 'POST') {
        data = { ...request.postDataJSON(), id: String(entries.length + 1), cancelled: false }
        entries.push(data)
      } else if (path === '/api/income' && request.method() === 'POST') {
        data = { ...request.postDataJSON(), id: String(incomeEntries.length + 1), cancelled: false }
        incomeEntries.push(data)
      } else if (path.startsWith('/api/income/') && request.method() === 'PUT') {
        const index = incomeEntries.findIndex(e => e.id === path.split('/')[3])
        incomeEntries[index] = { ...incomeEntries[index], ...request.postDataJSON() }
        data = incomeEntries[index]
      } else if (path.startsWith('/api/income/') && path.endsWith('/cancel')) {
        const entry = incomeEntries.find(e => e.id === path.split('/')[3])
        entry.cancelled = true; entry.cancel_reason = request.postDataJSON().reason
        data = entry
      } else if (path === '/api/income') {
        const items = incomeEntries.filter(e => url.searchParams.get('include_cancelled') === 'true' || !e.cancelled)
        const active = items.filter(e => !e.cancelled)
        const received = active.filter(e => e.status === 'received').reduce((sum, e) => sum + Number(e.amount), 0)
        const expected = active.filter(e => e.status === 'expected').reduce((sum, e) => sum + Number(e.amount), 0)
        data = { items, total: items.length, total_amount: received + expected, received, expected }
      } else if (path.startsWith('/api/expenses/') && path.endsWith('/cancel')) {
        entries[0].cancelled = true
        entries[0].cancel_reason = request.postDataJSON().reason
        data = entries[0]
      } else if (path === '/api/expenses') {
        const items = [...entries.filter(e => url.searchParams.get('include_cancelled') === 'true' || !e.cancelled), ...allowance()]
        data = { items, total: items.length }
      } else throw new Error(`Unexpected API request: ${request.method()} ${path}`)
      return route.fulfill({ json: data })
    }
    const file = path.startsWith('/assets/') ? path.slice(1) : 'index.html'
    const contentType = file.endsWith('.js') ? 'text/javascript' : file.endsWith('.css') ? 'text/css' : 'text/html'
    return route.fulfill({ body: await readFile(resolve('dist', file)), contentType })
  })
  await page.goto('http://expense.test/expenses')
  // The ledger opens on the current month rather than the whole year.
  const thisMonth = new Date().toISOString().slice(0, 7)
  assert.equal(await page.getByLabel('Month', { exact: true }).inputValue(), thisMonth)
  assert.equal(await page.getByLabel('From', { exact: true }).inputValue(), `01/${thisMonth.slice(5, 7)}/${thisMonth.slice(0, 4)}`)
  await page.getByRole('button', { name: 'Next month' }).click()
  const next = new Date(Number(thisMonth.slice(0, 4)), Number(thisMonth.slice(5, 7)), 1)
  assert.equal(await page.getByLabel('Month', { exact: true }).inputValue(),
    `${next.getFullYear()}-${String(next.getMonth() + 1).padStart(2, '0')}`)
  await page.getByRole('button', { name: 'Academic year', exact: true }).click()
  await page.waitForFunction(() => document.querySelector('input[aria-label="From"]').value === '01/06/2026')
  assert.equal(await page.getByLabel('To', { exact: true }).inputValue(), '31/05/2027')
  assert.equal(await page.getByLabel('Month', { exact: true }).inputValue(), '')
  await page.getByLabel('From', { exact: true }).locator('..').locator('input[type="date"]').evaluate(element => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(element, '2026-08-14')
    element.dispatchEvent(new Event('input', { bubbles: true }))
    element.dispatchEvent(new Event('change', { bubbles: true }))
  })
  await page.waitForFunction(() => document.querySelector('input[aria-label="From"]').value === '14/08/2026')
  await page.getByRole('button', { name: 'Academic year', exact: true }).click()
  await page.waitForFunction(() => document.querySelector('input[aria-label="From"]').value === '01/06/2026')
  await page.getByRole('button', { name: '+ Add expense' }).click()
  await page.getByLabel('Amount', { exact: true }).fill('12500')
  await page.getByLabel('Paid to', { exact: true }).fill('Meera')
  await page.getByLabel('Description', { exact: true }).fill('Teacher salary')
  await page.getByLabel('Payment date', { exact: true }).fill('31/02/2026')
  await page.getByRole('button', { name: 'Save expense', exact: true }).click()
  assert.equal(entries.length, 0, 'Impossible dates must not save the previous valid date')
  await page.getByLabel('Payment date', { exact: true }).fill('10/04/2027')
  await page.getByRole('button', { name: 'Save expense', exact: true }).click()
  assert.equal(entries.length, 0, 'Future paid dates must remain invalid')
  await page.getByLabel('Payment date', { exact: true }).fill('15062026')
  assert.equal(await page.getByLabel('Payment date', { exact: true }).inputValue(), '15/06/2026')
  await page.getByRole('button', { name: 'Save expense', exact: true }).click()
  await page.getByText('Teacher salary', { exact: true }).waitFor()
  assert.equal(entries[0].paid_on, '2026-06-15')
  const profit = page.locator('.stat').filter({ hasText: /net profit/i })
  const totalIncome = page.locator('.stat').filter({ hasText: 'Total income' })
  await totalIncome.getByText('₹20,000.00', { exact: true }).waitFor()
  await profit.getByText('₹7,500.00', { exact: true }).waitFor()
  assert.equal(entries[0].salary_month.length, 7)
  await page.getByRole('link', { name: 'Reports', exact: false }).click()
  await profit.getByText('₹7,500.00', { exact: true }).waitFor()
  await page.getByRole('link', { name: 'Expenses', exact: false }).click()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  await page.getByLabel('Cancellation reason').fill('Duplicate salary')
  await page.getByRole('button', { name: 'Cancel expense', exact: true }).click()
  await profit.getByText('₹20,000.00', { exact: true }).waitFor()
  await page.getByLabel('Show cancelled').check()
  await page.getByText('Cancelled: Duplicate salary').waitFor()
  payrollEnabled = true
  await page.reload()
  await page.getByText('Projected net profit', { exact: true }).waitFor()
  await profit.getByText('₹19,000.00', { exact: true }).waitFor()
  await page.getByRole('button', { name: 'Record payment' }).click()
  assert.equal(await page.getByLabel('Employee', { exact: true }).inputValue(), employeeKey)
  await page.getByRole('button', { name: 'Save expense', exact: true }).click()
  await page.getByRole('dialog').waitFor({ state: 'hidden' })
  await profit.getByText('₹19,000.00', { exact: true }).waitFor()
  assert.equal(allowance().length, 0)
  await page.getByRole('button', { name: '+ Add expense' }).click()
  await page.getByLabel('Expense status').selectOption('planned')
  await page.getByLabel('Expense category').selectOption('function')
  await page.getByLabel('Amount', { exact: true }).fill('500')
  await page.getByLabel('Payment date', { exact: true }).fill('10/04/2027')
  await page.getByLabel('Paid to', { exact: true }).fill('Supplier')
  await page.getByLabel('Description', { exact: true }).fill('Annual function')
  await page.getByRole('button', { name: 'Save expense', exact: true }).click()
  await profit.getByText('₹18,500.00', { exact: true }).waitFor()
  await page.getByRole('button', { name: 'Today', exact: true }).click()
  await totalIncome.getByText('₹20,000.00', { exact: true }).waitFor()
  await page.getByRole('link', { name: 'Manage additional income', exact: true }).click()
  await page.getByRole('button', { name: '+ Add income', exact: true }).click()
  await page.getByLabel('Income category', { exact: true }).selectOption('karate')
  await page.getByLabel('Income amount', { exact: true }).fill('1000')
  await page.getByLabel('Income status', { exact: true }).selectOption('expected')
  await page.getByLabel('Income date', { exact: true }).fill('15/07/2026')
  await page.getByLabel('Student or payer', { exact: true }).fill('Karate group')
  await page.getByLabel('Income description', { exact: true }).fill('July karate classes')
  await page.getByRole('button', { name: 'Save income', exact: true }).click()
  await page.getByText('July karate classes', { exact: true }).waitFor()
  await page.getByRole('button', { name: 'Edit', exact: true }).click()
  await page.getByLabel('Income status', { exact: true }).selectOption('received')
  await page.getByRole('button', { name: 'Save income', exact: true }).click()
  await page.getByRole('dialog').waitFor({ state: 'hidden' })
  assert.equal(incomeEntries.length, 1)
  assert.equal(incomeEntries[0].status, 'received')
  await page.getByRole('link', { name: 'View total income & profit', exact: true }).click()
  await totalIncome.getByText('₹21,000.00', { exact: true }).waitFor()
  await profit.getByText('₹19,500.00', { exact: true }).waitFor()
  await page.getByRole('link', { name: 'Manage additional income', exact: true }).click()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  await page.getByLabel('Income cancellation reason').fill('Duplicate extra charge')
  await page.getByRole('button', { name: 'Cancel income', exact: true }).click()
  await page.getByRole('dialog').waitFor({ state: 'hidden' })
  await page.getByRole('link', { name: 'View total income & profit', exact: true }).click()
  await totalIncome.getByText('₹20,000.00', { exact: true }).waitFor()
  await page.setViewportSize({ width: 390, height: 844 })
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
  assert.deepEqual(errors, [])
  console.log('PASS: DD/MM/YYYY in en-US, calendar selection, invalid/future dates, ISO requests, finance workflows, mobile layout.')
} finally {
  await browser.close()
}
