import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Card, Empty, Field, Loading, Modal, StatCard } from '../components/ui'
import DateInput from '../components/DateInput'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../components/Toast'
import api, { errorMessage } from '../lib/api'
import { formatDate, modeLabel, money, toInputDate } from '../lib/format'

const today = () => toInputDate(new Date())
function requestId() {
  if (crypto.randomUUID) return crypto.randomUUID()
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 15) | 64
  bytes[8] = (bytes[8] & 63) | 128
  const hex = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}
const MONTH_CHOICES = Array.from({ length: 12 }, (_, i) => i + 1)
const nextMonth = issued => { const [y, m] = issued.split('-').map(Number); return toInputDate(new Date(y, m, 1)).slice(0, 7) }
// Mirrors services/advances.spread: equal parts, the last absorbs rounding.
function spread(totalCents, firstMonth, months) {
  if (!firstMonth || totalCents <= 0) return []
  const [year, month] = firstMonth.split('-').map(Number)
  const installment = Math.round(totalCents / months)
  let remaining = totalCents
  return Array.from({ length: months }, (_, index) => {
    const value = index === months - 1 ? remaining : Math.min(installment, remaining)
    remaining -= value
    return { month: toInputDate(new Date(year, month - 1 + index, 1)).slice(0, 7), amount: value / 100 }
  })
}
function schedule(amount, issued, months = 5) {
  if (!issued || !Number(amount)) return []
  return spread(Math.round(Number(amount) * 100), nextMonth(issued), Number(months) || 5)
}
// Mirrors services/advances.spread_fixed: a fixed amount each month, the last takes the rest.
function spreadFixed(totalCents, firstMonth, perMonth) {
  const step = Math.round(Number(perMonth) * 100)
  if (!firstMonth || totalCents <= 0 || step <= 0) return []
  const [year, month] = firstMonth.split('-').map(Number)
  const rows = []
  for (let remaining = totalCents, i = 0; remaining > 0 && i < 240; i++) {
    const value = Math.min(step, remaining)
    rows.push({ month: toInputDate(new Date(year, month - 1 + i, 1)).slice(0, 7), amount: value / 100 })
    remaining -= value
  }
  return rows
}
// Mirrors services/advances.respread_schedule: past months keep only what was really
// recovered; everything still owed is spread from the start month.
function toppedUp(advance, edit) {
  if (!edit.issued_on) return []
  const first = edit.start_month || nextMonth(edit.issued_on)
  const kept = advance.schedule.filter(r => r.month < first && r.recovered > 0).map(r => ({ month: r.month, amount: r.recovered }))
  const keptCents = kept.reduce((t, r) => t + Math.round(r.amount * 100), 0)
  const rest = Math.round((advance.amount + Number(edit.amount || 0)) * 100) - keptCents
  return [...kept, ...(edit.by === 'fixed' ? spreadFixed(rest, first, edit.monthly_amount) : spread(rest, first, Number(edit.months) || 5))]
}
const nextOpen = r => r.schedule.find(s => s.remaining > 0) || r.schedule[r.schedule.length - 1]
const plural = n => `${n} month${n > 1 ? 's' : ''}`

export default function SalaryAdvances() {
  const { canManage, isAdmin } = useAuth()
  const toast = useToast()
  const [data, setData] = useState(null)
  const [people, setPeople] = useState([])
  const [loading, setLoading] = useState(true)
  const [form, setForm] = useState(null)
  const [detail, setDetail] = useState(null)
  const [cancel, setCancel] = useState(null)
  const [topUp, setTopUp] = useState(null)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [employee, setEmployee] = useState('')
  const [showClosed, setShowClosed] = useState(false)
  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [advances, payroll] = await Promise.all([api.get('/api/salary-advances'), api.get('/api/expenses/payroll')])
      setData(advances.data); setPeople(payroll.data)
    } catch (err) { setData(null); toast.error(errorMessage(err)) }
    finally { setLoading(false) }
  }, [toast])
  useEffect(() => { load() }, [load])
  const add = () => setForm({ employee_key: '', amount: '', issued_on: today(), months: 5, mode: 'cash', reference: '', notes: '', request_id: requestId() })
  // Start after this employee's other open advances finish, so deductions do not stack.
  const defaultStart = advance => {
    const others = (data?.items || []).filter(r => r.id !== advance.id && r.employee_key === advance.employee_key && r.status === 'recovering')
    const lastOther = others.map(r => r.schedule[r.schedule.length - 1].month).sort().pop()
    const soonest = nextMonth(today())
    return lastOther && nextMonth(`${lastOther}-01`) > soonest ? nextMonth(`${lastOther}-01`) : soonest
  }
  const openTopUp = advance => setTopUp({ advance, amount: '', issued_on: today(), by: 'fixed', months: 5, monthly_amount: String(nextOpen(advance).amount || ''), start_month: defaultStart(advance), mode: 'cash', reference: '', notes: '', request_id: requestId() })
  const changeTopUp = (key, value) => setTopUp(t => ({ ...t, [key]: value, request_id: requestId() }))
  const saveTopUp = async e => {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    try {
      const { advance, by, ...body } = topUp
      await api.post(`/api/salary-advances/${advance.id}/top-up`, {
        ...body, amount: body.amount || 0, months: Number(body.months),
        monthly_amount: by === 'fixed' ? body.monthly_amount : null,
      })
      setTopUp(null)
      toast.success(Number(body.amount) > 0 ? 'Top-up recorded. Recovery re-spread from next month.' : 'Recovery updated.')
      await load()
    } catch (err) { toast.error(errorMessage(err)) }
    finally { setBusy(false) }
  }
  const change = (key, value) => setForm(f => ({ ...f, [key]: value, request_id: requestId() }))
  const save = async e => {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    try {
      await api.post('/api/salary-advances', { ...form, months: Number(form.months) })
      setForm(null); toast.success('Advance recorded. Recovery starts next month.'); await load()
    } catch (err) { toast.error(errorMessage(err)) }
    finally { setBusy(false) }
  }
  const cancelAdvance = async e => {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    try {
      await api.post(`/api/salary-advances/${cancel.id}/cancel`, { reason })
      setCancel(null); toast.success('Incorrect advance cancelled.'); await load()
    } catch (err) { toast.error(errorMessage(err)) }
    finally { setBusy(false) }
  }
  const rows = (data?.items || []).filter(r => (!employee || r.employee_key === employee) && (showClosed || r.status === 'recovering'))
  return <div className="stack">
    <Card title="Salary advances" subtitle="Recovered in equal monthly parts from next month's salary — 5 months unless you choose otherwise. Salaries are recorded as paid automatically on the 1st, so recoveries happen without manual entry." actions={canManage && <button className="btn primary" onClick={add}>+ Record advance</button>}>
      <p className="muted">Record money already given to a teaching or non-teaching employee. The advance is tracked separately from salary expenses. Each salary payment shows the gross salary, recovery and net amount to pay.</p>
      <Link className="btn" to="/expenses">Record salary payments</Link>
    </Card>
    {loading ? <Loading /> : !data ? <Empty title="Could not load advances" action={<button className="btn" onClick={load}>Retry</button>} /> : <>
      <div className="grid cols-3">
        <StatCard icon="₹" label="Advances paid out" value={money(data.total_advanced)} hint="All employees, excluding cancelled entries" />
        <StatCard icon="₹" label="Recovered from salary" value={<span className="text-green">{money(data.total_recovered)}</span>} />
        <StatCard icon="₹" label="Outstanding advances" value={<span className="text-red">{money(data.total_outstanding)}</span>} />
      </div>
      <Card title="Advance register" subtitle="Recovery is taken when each month's salary is recorded as paid (automatically on the 1st). Unpaid installments carry forward; deductions never exceed the salary. Use Top up to give more money or change the recovery months.">
        <div className="row" style={{ marginBottom: 16 }}>
          <Field label="Employee"><select aria-label="Advance employee filter" value={employee} onChange={e => setEmployee(e.target.value)}><option value="">All employees</option>{[...new Map(data.items.map(r => [r.employee_key, r.payee])).entries()].map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></Field>
          <label><input type="checkbox" checked={showClosed} onChange={e => setShowClosed(e.target.checked)} /> Include repaid / cancelled</label>
        </div>
        {!rows.length ? <Empty title="No outstanding advances" /> : <div className="table-wrap"><table className="data"><thead><tr><th>Employee</th><th>Issued</th><th className="num">Advance</th><th>Recovery</th><th className="num">Recovered</th><th className="num">Outstanding</th><th>Actions</th></tr></thead>
          <tbody>{rows.map(r => <tr key={r.id}><td><div className="strong">{r.payee}</div><span className="badge">{r.status}</span></td><td>{formatDate(r.issued_on)}<div className="cell-sub">{modeLabel(r.mode)} {r.reference}</div></td><td className="num">{money(r.amount)}{r.top_ups?.some(t => t.amount > 0) && <div className="cell-sub">incl. top-up {money(r.top_ups.reduce((t, x) => t + x.amount, 0))}</div>}</td><td>{money(nextOpen(r).amount)}/month<div className="cell-sub">{r.status === 'recovering' ? `Next ${nextOpen(r).month} · ends ${r.schedule[r.schedule.length - 1].month}` : `From ${r.schedule[0].month}`}</div></td><td className="num text-green">{money(r.recovered)}</td><td className="num text-red">{money(r.outstanding)}</td><td><div className="row"><button className="btn sm" onClick={() => setDetail(r)}>Schedule</button>{canManage && r.status === 'recovering' && <button className="btn sm" onClick={() => openTopUp(r)}>Edit / Top up</button>}{isAdmin && !r.cancelled && r.recovered === 0 && <button className="btn danger sm" onClick={() => { setCancel(r); setReason('') }}>Cancel</button>}</div></td></tr>)}</tbody>
        </table></div>}
      </Card>
    </>}
    {form && <Modal title="Record salary advance" onClose={() => !busy && setForm(null)}><form className="stack" onSubmit={save}>
      <div className="grid cols-2">
        <Field label="Employee" required><select aria-label="Advance employee" required value={form.employee_key} onChange={e => change('employee_key', e.target.value)}><option value="">Select employee</option>{people.filter(p => p.salary > 0 && p.status !== 'inactive').map(p => <option key={p.employee_key} value={p.employee_key}>{p.payee} ({p.kind === 'teacher' ? 'Teacher' : 'Non-teaching'} · {money(p.salary)}/month)</option>)}</select></Field>
        <Field label="Advance amount" required><input aria-label="Advance amount" required type="number" min="1" max="9999999999.99" step="0.01" value={form.amount} onChange={e => change('amount', e.target.value)} /></Field>
        <Field label="Date paid to employee" required><DateInput aria-label="Advance date" required max={today()} value={form.issued_on} onChange={e => change('issued_on', e.target.value)} /></Field>
        <Field label="Payment mode"><select aria-label="Advance payment mode" value={form.mode} onChange={e => change('mode', e.target.value)}>{['cash', 'upi', 'card', 'cheque', 'bank_transfer'].map(mode => <option key={mode} value={mode}>{modeLabel(mode)}</option>)}</select></Field>
        <Field label="Reference"><input aria-label="Advance reference" maxLength={150} value={form.reference} onChange={e => change('reference', e.target.value)} /></Field>
        <Field label="Reason / notes"><input aria-label="Advance notes" maxLength={2000} value={form.notes} onChange={e => change('notes', e.target.value)} /></Field>
        <Field label="Recover over" hint="Number of monthly salaries, starting next month"><select aria-label="Recovery months" value={form.months} onChange={e => change('months', e.target.value)}>{MONTH_CHOICES.map(n => <option key={n} value={n}>{plural(n)}{n === 5 ? ' (standard)' : ''}</option>)}</select></Field>
      </div>
      {Number(form.amount) > 0 && <Card title="Recovery preview"><div className="row" style={{ flexWrap: 'wrap' }}>{schedule(form.amount, form.issued_on, form.months).map(r => <span className="badge" key={r.month}>{r.month}: {money(r.amount)}</span>)}</div><p className="small muted">Equal parts of the advance, not a share of salary. No interest. Recovery may extend if a salary payment is too small or skipped.</p></Card>}
      <button className="btn primary" disabled={busy}>{busy ? 'Saving...' : 'Save advance'}</button>
    </form></Modal>}
    {detail && <Modal title={`${detail.payee} · ${money(detail.amount)} advance`} onClose={() => setDetail(null)}>
      <p className="muted">{detail.notes || 'Recovery schedule'}</p>{detail.top_ups?.length > 0 && <ul className="small">{detail.top_ups.map(t => <li key={t.request_id}>{formatDate(t.issued_on)}: {t.amount > 0 ? `top-up ${money(t.amount)}` : 'recovery months changed'} · over {plural(t.months)}{t.notes ? ` · ${t.notes}` : ''}</li>)}</ul>}{detail.cancelled && <p className="text-red">Cancelled: {detail.cancel_reason}</p>}
      <div className="table-wrap"><table className="data"><thead><tr><th>Month</th><th className="num">Scheduled</th><th className="num">Recovered</th><th className="num">Remaining</th></tr></thead><tbody>{detail.schedule.map(r => <tr key={r.month}><td>{r.month}</td><td className="num">{money(r.amount)}</td><td className="num text-green">{money(r.recovered)}</td><td className="num">{money(r.remaining)}</td></tr>)}</tbody></table></div>
    </Modal>}
    {topUp && <Modal title={`Edit recovery / top up · ${topUp.advance.payee}`} onClose={() => !busy && setTopUp(null)}><form className="stack" onSubmit={saveTopUp}>
      <p className="muted">Outstanding now: <b>{money(topUp.advance.outstanding)}</b> of {money(topUp.advance.amount)}. Recoveries already taken stay as they are; everything still owed (plus any extra money given) is recovered from the start month.</p>
      <div className="grid cols-2">
        <Field label="Additional amount given" hint="Leave empty to only change how it is recovered"><input aria-label="Top-up amount" type="number" min="0" max="9999999999.99" step="0.01" placeholder="0" value={topUp.amount} onChange={e => changeTopUp('amount', e.target.value)} /></Field>
        <Field label="Date" required><DateInput aria-label="Top-up date" required min={toInputDate(topUp.advance.issued_on)} max={today()} value={topUp.issued_on} onChange={e => changeTopUp('issued_on', e.target.value)} /></Field>
        <Field label="Recover by"><select aria-label="Recovery method" value={topUp.by} onChange={e => changeTopUp('by', e.target.value)}><option value="fixed">Fixed amount per month</option><option value="months">Number of months</option></select></Field>
        {topUp.by === 'fixed'
          ? <Field label="Amount per month" required hint="The last month takes whatever is left"><input aria-label="Recovery per month" required type="number" min="1" step="0.01" value={topUp.monthly_amount} onChange={e => changeTopUp('monthly_amount', e.target.value)} /></Field>
          : <Field label="Recover over"><select aria-label="Top-up recovery months" value={topUp.months} onChange={e => changeTopUp('months', e.target.value)}>{MONTH_CHOICES.map(n => <option key={n} value={n}>{plural(n)}</option>)}</select></Field>}
        <Field label="Start from" required hint="Defaults to after this employee's other advance finishes"><input aria-label="Recovery start month" required type="month" min={topUp.issued_on ? nextMonth(topUp.issued_on) : undefined} value={topUp.start_month} onChange={e => changeTopUp('start_month', e.target.value)} /></Field>
        {Number(topUp.amount) > 0 && <Field label="Payment mode"><select aria-label="Top-up payment mode" value={topUp.mode} onChange={e => changeTopUp('mode', e.target.value)}>{['cash', 'upi', 'card', 'cheque', 'bank_transfer'].map(mode => <option key={mode} value={mode}>{modeLabel(mode)}</option>)}</select></Field>}
        {Number(topUp.amount) > 0 && <Field label="Reference"><input aria-label="Top-up reference" maxLength={150} value={topUp.reference} onChange={e => changeTopUp('reference', e.target.value)} /></Field>}
        <Field label="Reason / notes"><input aria-label="Top-up notes" maxLength={2000} value={topUp.notes} onChange={e => changeTopUp('notes', e.target.value)} /></Field>
      </div>
      <Card title={`New total ${money(topUp.advance.amount + Number(topUp.amount || 0))} · outstanding ${money(topUp.advance.outstanding + Number(topUp.amount || 0))}`}><div className="row" style={{ flexWrap: 'wrap' }}>{toppedUp(topUp.advance, topUp).map(r => <span className="badge" key={r.month}>{r.month}: {money(r.amount)}</span>)}</div></Card>
      <button className="btn primary" disabled={busy}>{busy ? 'Saving...' : Number(topUp.amount) > 0 ? 'Save top-up' : 'Save recovery'}</button>
    </form></Modal>}
    {cancel && <Modal title="Cancel incorrect advance" onClose={() => !busy && setCancel(null)}><form className="stack" onSubmit={cancelAdvance}><p>Cancel {money(cancel.amount)} for {cancel.payee}. This corrects the register only; it does not return money from the employee.</p><Field label="Reason" required><input aria-label="Advance cancellation reason" required minLength={3} maxLength={500} value={reason} onChange={e => setReason(e.target.value)} /></Field><button className="btn danger" disabled={busy}>{busy ? 'Cancelling...' : 'Cancel advance'}</button></form></Modal>}
  </div>
}
