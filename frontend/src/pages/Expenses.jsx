import DateInput from '../components/DateInput'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Card, Empty, Field, Loading, Modal, Pagination } from '../components/ui'
import FinancialSummary, { expenseCategories } from '../components/FinancialSummary'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../components/Toast'
import api, { errorMessage } from '../lib/api'
import { formatDate, modeLabel, money, toInputDate } from '../lib/format'
import { academicPeriod } from '../lib/finance'
import { Link } from 'react-router-dom'

const today = () => toInputDate(new Date())
const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
// 'YYYY-MM' -> first and last day as input dates
function monthRange(month) {
  const [y, m] = month.split('-').map(Number)
  return { from: `${month}-01`, to: toInputDate(new Date(y, m, 0)) }
}
function monthsBetween(from, to) {
  const out = []
  let [y, m] = from.slice(0, 7).split('-').map(Number)
  while (`${y}-${String(m).padStart(2, '0')}` <= to.slice(0, 7)) {
    out.push(`${y}-${String(m).padStart(2, '0')}`)
    m += 1; if (m > 12) { m = 1; y += 1 }
  }
  return out
}
const monthLabel = month => `${MONTH_NAMES[Number(month.slice(5, 7)) - 1]} ${month.slice(0, 4)}`
const blank = () => ({ description: '', category: 'salary', amount: '', paid_on: today(), payee: '', salary_month: today().slice(0, 7), mode: 'bank_transfer', reference: '', notes: '', status: 'paid', employee_key: null })

export default function Expenses() {
  const { canManage, isAdmin, school } = useAuth()
  const year = academicPeriod(school)
  const toast = useToast()
  const months = monthsBetween(year.from, year.to)
  // Open on the current month: the year view lists every future salary allowance first.
  const startMonth = months.includes(today().slice(0, 7)) ? today().slice(0, 7) : ''
  const [month, setMonth] = useState(startMonth)
  const [from, setFrom] = useState(startMonth ? monthRange(startMonth).from : year.from)
  const [to, setTo] = useState(startMonth ? monthRange(startMonth).to : year.to)
  const showMonth = m => { setMonth(m); if (m) { const r = monthRange(m); setFrom(r.from); setTo(r.to) } setPage(1) }
  const showRange = (f, t) => { setMonth(''); setFrom(f); setTo(t); setPage(1) }
  const monthIndex = months.indexOf(month)
  const [people, setPeople] = useState([])
  const [category, setCategory] = useState('')
  const [includeCancelled, setIncludeCancelled] = useState(false)
  const [page, setPage] = useState(1)
  const [data, setData] = useState(null)
  const [summary, setSummary] = useState(null)
  const [loading, setLoading] = useState(true)
  const [form, setForm] = useState(null)
  const [cancel, setCancel] = useState(null)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [revision, setRevision] = useState(0)
  const [salaryPreview, setSalaryPreview] = useState(null)
  const [previewError, setPreviewError] = useState('')
  const generation = useRef(0)
  const validPeriod = from && to && from <= to
  const load = useCallback(async () => {
    const current = ++generation.current
    if (!from || !to || from > to) { setLoading(false); return }
    setLoading(true)
    try {
      const params = { date_from: from, date_to: to }
      const [entries, totals, payroll] = await Promise.all([
        api.get('/api/expenses', { params: { ...params, category: category || undefined, include_cancelled: includeCancelled, page, page_size: 25 } }),
        api.get('/api/expenses/summary', { params }),
        api.get('/api/expenses/payroll'),
      ])
      if (current === generation.current) { setData(entries.data); setSummary(totals.data); setPeople(payroll.data) }
    } catch (err) {
      if (current === generation.current) { setData(null); setSummary(null); toast.error(errorMessage(err)) }
    } finally { if (current === generation.current) setLoading(false) }
  }, [from, to, category, includeCancelled, page, toast, revision])
  useEffect(() => { load(); return () => { generation.current++ } }, [load])
  useEffect(() => {
    let active = true
    setSalaryPreview(null); setPreviewError('')
    if (form?.category === 'salary' && form.employee_key && form.salary_month && Number(form.amount) > 0) {
      api.post('/api/salary-advances/salary-preview', { employee_key: form.employee_key, salary_month: form.salary_month, amount: form.amount })
        .then(({ data }) => { if (active) setSalaryPreview(data) })
        .catch(err => { if (active) setPreviewError(errorMessage(err)) })
    }
    return () => { active = false }
  }, [form?.category, form?.employee_key, form?.salary_month, form?.amount, revision])
  const change = (key, value) => setForm(f => ({ ...f, [key]: value }))
  const save = async e => {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    try {
      const payload = { ...form, amount: form.amount, rent_month: form.category === 'rent' ? (form.rent_month || null) : null, salary_month: form.category === 'salary' ? form.salary_month : null,
        expected_advance_deduction: form.category === 'salary' && salaryPreview ? salaryPreview.deduction : undefined }
      if (form.id) await api.put(`/api/expenses/${form.id}`, payload)
      else await api.post('/api/expenses', payload)
      toast.success('Expense saved. Totals updated.')
      // Show the saved payment even when it falls outside the previous filter.
      const ledgerDate = form.category === 'rent' && form.rent_month ? `${form.rent_month}-01` : form.paid_on
      if (month && months.includes(ledgerDate.slice(0, 7))) showMonth(ledgerDate.slice(0, 7))
      else if (!from || !to || ledgerDate < from || ledgerDate > to) showRange(!from || ledgerDate < from ? `${ledgerDate.slice(0, 7)}-01` : from, !to || ledgerDate > to ? ledgerDate : to)
      setCategory(''); setPage(1); setForm(null)
      setRevision(v => v + 1)
    } catch (err) {
      toast.error(errorMessage(err))
      if (err.response?.status === 409) setRevision(v => v + 1)
    }
    finally { setBusy(false) }
  }
  const cancelExpense = async e => {
    e.preventDefault(); setBusy(true)
    try {
      await api.post(`/api/expenses/${cancel.id}/cancel`, { reason })
      setCancel(null); setReason(''); toast.success('Expense cancelled. Totals updated.'); await load()
    } catch (err) { toast.error(errorMessage(err)) }
    finally { setBusy(false) }
  }
  return <div className="stack">
    <Card title="Expense ledger dates" subtitle={`Academic year: ${formatDate(year.from)} – ${formatDate(year.to)}. Rent with a rent month is filtered by the first day of that month; other expenses use their payment date. Filter dates below; the annual forecast is shown separately.`} actions={canManage && <button className="btn primary" onClick={() => setForm(blank())}>+ Add expense</button>}>
      <div className="row" style={{ flexWrap: 'wrap', alignItems: 'flex-end' }}>
        <Field label="Month">
          <div className="row" style={{ gap: 6, flexWrap: 'nowrap' }}>
            <button type="button" className="btn" aria-label="Previous month" disabled={monthIndex <= 0} onClick={() => showMonth(months[monthIndex - 1])}>‹</button>
            <select aria-label="Month" value={month} onChange={e => e.target.value ? showMonth(e.target.value) : showRange(year.from, year.to)}>
              <option value="">Whole year / custom dates</option>
              {months.map(m => <option key={m} value={m}>{monthLabel(m)}</option>)}
            </select>
            <button type="button" className="btn" aria-label="Next month" disabled={monthIndex < 0 || monthIndex >= months.length - 1} onClick={() => showMonth(months[monthIndex + 1])}>›</button>
          </div>
        </Field>
        <Field label="From"><DateInput aria-label="From"  value={from} onChange={e => showRange(e.target.value, to)} /></Field>
        <Field label="To"><DateInput aria-label="To"  value={to} onChange={e => showRange(from, e.target.value)} /></Field>
        <button className="btn" onClick={() => showMonth(today().slice(0, 7))} disabled={!months.includes(today().slice(0, 7))}>This month</button>
        <button className="btn" onClick={() => showRange(today(), today())}>Today</button>
        <button className="btn" onClick={() => showRange(year.from, year.to)}>Academic year</button>
        <Link className="btn" to="/salary-advances">Salary advances</Link>
      </div>
      {!validPeriod && <p className="text-red">Choose a valid date range with From on or before To.</p>}
    </Card>
    {validPeriod && (loading ? <Loading /> : !data ? <Empty title="Could not load expenses" action={<button className="btn" onClick={load}>Retry</button>} /> : <>
      <FinancialSummary summary={summary} />
      <Card title="Expense ledger" subtitle="Salaries are paid on the 1st: once a month has started, each active employee's salary is recorded as paid automatically (advance recoveries included). Later months show as salary allowances until then. Months with a salary already entered by hand are left as they are.">
        <div className="row" style={{ marginBottom: 16, flexWrap: 'wrap' }}>
          <Field label="Category"><select aria-label="Category filter" value={category} onChange={e => { setCategory(e.target.value); setPage(1) }}><option value="">All categories</option>{Object.entries(expenseCategories).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></Field>
          <label><input type="checkbox" checked={includeCancelled} onChange={e => { setIncludeCancelled(e.target.checked); setPage(1) }} /> Show cancelled</label>
          <div className="row" style={{ flexWrap: 'wrap' }} aria-label="Expense totals for selected dates">
            {Object.entries(expenseCategories).filter(([key]) => !category || key === category).map(([key, label]) => <span className="badge" key={key}>{label} = {money(summary?.period_by_category?.find(c => c.key === key)?.amount || 0)}</span>)}
          </div>
        </div>
        <p className="small muted">Category totals cover all entries in the selected dates, including paid and planned expenses. Cancelled entries are excluded.</p>
        {!data.items.length ? <Empty title="No expenses found" hint="Add salaries, activities, functions or purchases to start tracking expenses." /> : <div className="table-wrap"><table className="data">
          <thead><tr><th>Expense date</th><th>Expense</th><th>Category</th><th>Recipient</th><th>Mode / reference</th><th className="num">Amount</th><th>Actions</th></tr></thead>
          <tbody>{data.items.map(item => <tr key={item.id}>
            <td className="nowrap">{formatDate(item.paid_on)}</td>
            <td><div className="strong">{item.description}</div><span className={`badge${item.status === 'planned' ? '' : ' green'}`}>{item.status === 'planned' ? (item.automatic ? 'Salary allowance' : 'Planned') : item.automatic_payment ? 'Paid · auto' : 'Paid'}</span>{item.notes && <div className="cell-sub">{item.notes}</div>}{item.cancelled && <div className="text-red">Cancelled: {item.cancel_reason}</div>}</td>
            <td>{expenseCategories[item.category]}{item.salary_month && <div className="cell-sub">Salary: {item.salary_month}</div>}{item.rent_month && <div className="cell-sub">Rent: {item.rent_month}</div>}</td><td>{item.payee}</td>
            <td>{modeLabel(item.mode)}<div className="cell-sub">{item.reference}</div></td><td className="num strong">{money(item.amount)}{item.advance_deduction > 0 && <div className="cell-sub">Advance recovery: {money(item.advance_deduction)}<br />Net {item.status === 'planned' ? 'to pay' : 'paid'}: {money(item.net_paid)}</div>}</td>
            <td>{!item.cancelled && <div className="row">{canManage && (item.automatic ? <button className="btn sm" onClick={() => setForm({ ...item, id: undefined, status: 'paid', paid_on: today(), notes: '' })}>Record payment</button> : !item.advance_recoveries?.length && <button className="btn sm" onClick={() => setForm({ ...item, paid_on: item.paid_on.slice(0, 10) })}>Edit</button>)}{isAdmin && !item.automatic && <button className="btn sm danger" onClick={() => { setCancel(item); setReason('') }}>Cancel</button>}</div>}</td>
          </tr>)}</tbody>
        </table></div>}
        <Pagination page={page} pageSize={25} total={data.total} onChange={setPage} />
      </Card>
    </>)}
    {form && <Modal title={form.id ? 'Edit expense' : 'Add expense'} onClose={() => !busy && setForm(null)}>
      <form onSubmit={save} className="stack">
        <div className="grid cols-2">
          <Field label="Status"><select aria-label="Expense status" value={form.status || 'paid'} onChange={e => change('status', e.target.value)}><option value="paid">Paid</option><option value="planned">Planned / future expense</option></select></Field>
          <Field label="Category" required><select aria-label="Expense category" value={form.category} onChange={e => change('category', e.target.value)}>{Object.entries(expenseCategories).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></Field>
          <Field label={form.category === 'salary' ? 'Gross salary amount' : 'Amount'} required hint={form.category === 'salary' ? 'Before advance deductions. Enter the portion of gross salary being settled.' : undefined}><input aria-label="Amount" required type="number" min="0.01" max="9999999999.99" step="0.01" value={form.amount} onChange={e => change('amount', e.target.value)} /></Field>
          <Field label={form.status === 'planned' ? 'Planned date' : 'Payment date'} required hint="Enter today's date or any previous date. Choose Planned for future expenses."><DateInput aria-label="Payment date" required  max={form.status === 'planned' ? undefined : today()} value={form.paid_on} onChange={e => change('paid_on', e.target.value)} /></Field>
          {form.category === 'salary' && <Field label="Employee" hint="Select the employee so this entry replaces their monthly salary allowance."><select aria-label="Employee" value={form.employee_key || ''} onChange={e => {
            const person = people.find(p => p.employee_key === e.target.value)
            setForm(f => ({ ...f, employee_key: person?.employee_key || null, payee: person?.payee || f.payee, amount: person?.salary ?? f.amount }))
          }}><option value="">Other / manually entered recipient</option>{people.map(p => <option key={p.employee_key} value={p.employee_key}>{p.payee}{p.status === 'inactive' ? ' (Inactive)' : ''} ({p.kind === 'teacher' ? 'Teacher' : 'Non-teaching'} · {money(p.salary)}/month)</option>)}</select></Field>}
          {form.category === 'rent' && <Field label="Rent month" hint="Choose the month this rent covers. It determines the expense year and monthly totals, even if payment is later. Leave blank to use the payment date."><input aria-label="Rent month" type="month" min="1000-01" max="9999-12" value={form.rent_month || ''} onChange={e => change('rent_month', e.target.value)} /></Field>}
          {form.category === 'salary' && <Field label="Salary month" required><input aria-label="Salary month" required type="month" value={form.salary_month || ''} onChange={e => change('salary_month', e.target.value)} /></Field>}
          <Field label={['student_kit', 'franchise_marketing'].includes(form.category) ? 'Franchise / recipient' : 'Paid to (employee or supplier)'} required><input aria-label="Paid to" required maxLength={150} value={form.payee} onChange={e => change('payee', e.target.value)} /></Field>
          <Field label="Payment mode"><select aria-label="Payment mode" value={form.mode} onChange={e => change('mode', e.target.value)}>{['cash', 'upi', 'card', 'cheque', 'bank_transfer'].map(mode => <option key={mode} value={mode}>{modeLabel(mode)}</option>)}</select></Field>
          <Field label="Bill / transaction reference"><input aria-label="Reference" maxLength={150} value={form.reference} onChange={e => change('reference', e.target.value)} /></Field>
        </div>
        {form.category === 'salary' && form.employee_key && <Card title="Salary payout">
          {previewError ? <p className="text-red">{previewError}</p> : !salaryPreview ? <p className="muted">Calculating advance deductions...</p> : <>
            <div className="row" style={{ flexWrap: 'wrap' }}><span>Gross: {money(salaryPreview.gross)}</span><span className="text-red">Advance recovery: {money(salaryPreview.deduction)}</span><strong className="text-green">Net to pay: {money(salaryPreview.net_paid)}</strong></div>
            <p className="small muted">Saving a paid salary applies this recovery. The gross salary remains the expense; the advance is not added again.</p>
          </>}
        </Card>}
        {['student_kit', 'franchise_marketing'].includes(form.category) && <p className="small muted">{form.category === 'student_kit' ? 'Record uniforms and books together as one Student Kit expense paid by the school to the franchise.' : 'Record the marketing fee paid by the school to the franchise.'} Choose Planned / future expense for an amount still to be paid, then edit the same entry to Paid when settled.</p>}
        <Field label="Description" required><input aria-label="Description" required maxLength={250} placeholder="e.g. September teacher salary or Annual Day decorations" value={form.description} onChange={e => change('description', e.target.value)} /></Field>
        <Field label="Notes"><textarea aria-label="Notes" maxLength={2000} value={form.notes} onChange={e => change('notes', e.target.value)} /></Field>
        <button className="btn primary" disabled={busy || (form.category === 'salary' && form.employee_key && !salaryPreview)}>{busy ? 'Saving...' : 'Save expense'}</button>
      </form>
    </Modal>}
    {cancel && <Modal title="Cancel expense" onClose={() => !busy && setCancel(null)}><form className="stack" onSubmit={cancelExpense}>
      <p>{cancel.description} ({money(cancel.amount)}) will be cancelled. Its record will remain in the ledger.{cancel.category === 'salary' ? ' The matching salary allowance and any deducted advance balance will be restored until a replacement payment is recorded.' : ' It will be excluded from totals.'}</p>
      <Field label="Reason" required><input aria-label="Cancellation reason" required minLength={3} maxLength={500} value={reason} onChange={e => setReason(e.target.value)} /></Field>
      <button className="btn danger" disabled={busy}>{busy ? 'Cancelling...' : 'Cancel expense'}</button>
    </form></Modal>}
  </div>
}
