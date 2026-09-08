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
function schedule(amount, issued) {
  if (!issued || !Number(amount)) return []
  const [year, month] = issued.split('-').map(Number)
  const installment = Math.round(Number(amount) * 100 / 5)
  let remaining = Math.round(Number(amount) * 100)
  return Array.from({ length: 5 }, (_, index) => {
    const d = new Date(year, month + index, 1)
    const value = index === 4 ? remaining : Math.min(installment, remaining)
    remaining -= value
    return { month: toInputDate(d).slice(0, 7), amount: value / 100 }
  })
}

export default function SalaryAdvances() {
  const { canManage, isAdmin } = useAuth()
  const toast = useToast()
  const [data, setData] = useState(null)
  const [people, setPeople] = useState([])
  const [loading, setLoading] = useState(true)
  const [form, setForm] = useState(null)
  const [detail, setDetail] = useState(null)
  const [cancel, setCancel] = useState(null)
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
  const add = () => setForm({ employee_key: '', amount: '', issued_on: today(), mode: 'cash', reference: '', notes: '', request_id: requestId() })
  const change = (key, value) => setForm(f => ({ ...f, [key]: value, request_id: requestId() }))
  const save = async e => {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    try {
      await api.post('/api/salary-advances', form)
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
    <Card title="Salary advances" subtitle="Recover 20% of the original advance each month, starting the following month. A ₹5,000 advance is five ₹1,000 deductions." actions={canManage && <button className="btn primary" onClick={add}>+ Record advance</button>}>
      <p className="muted">Record money already given to a teaching or non-teaching employee. The advance is tracked separately from salary expenses. Each salary payment shows the gross salary, recovery and net amount to pay.</p>
      <Link className="btn" to="/expenses">Record salary payments</Link>
    </Card>
    {loading ? <Loading /> : !data ? <Empty title="Could not load advances" action={<button className="btn" onClick={load}>Retry</button>} /> : <>
      <div className="grid cols-3">
        <StatCard icon="₹" label="Advances paid out" value={money(data.total_advanced)} hint="All employees, excluding cancelled entries" />
        <StatCard icon="₹" label="Recovered from salary" value={<span className="text-green">{money(data.total_recovered)}</span>} />
        <StatCard icon="₹" label="Outstanding advances" value={<span className="text-red">{money(data.total_outstanding)}</span>} />
      </div>
      <Card title="Advance register" subtitle="Recovery is confirmed only when a salary payment is saved. Unpaid installments carry forward; deductions never exceed the salary being recorded.">
        <div className="row" style={{ marginBottom: 16 }}>
          <Field label="Employee"><select aria-label="Advance employee filter" value={employee} onChange={e => setEmployee(e.target.value)}><option value="">All employees</option>{[...new Map(data.items.map(r => [r.employee_key, r.payee])).entries()].map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></Field>
          <label><input type="checkbox" checked={showClosed} onChange={e => setShowClosed(e.target.checked)} /> Include repaid / cancelled</label>
        </div>
        {!rows.length ? <Empty title="No outstanding advances" /> : <div className="table-wrap"><table className="data"><thead><tr><th>Employee</th><th>Issued</th><th className="num">Advance</th><th>Recovery</th><th className="num">Recovered</th><th className="num">Outstanding</th><th>Actions</th></tr></thead>
          <tbody>{rows.map(r => <tr key={r.id}><td><div className="strong">{r.payee}</div><span className="badge">{r.status}</span></td><td>{formatDate(r.issued_on)}<div className="cell-sub">{modeLabel(r.mode)} {r.reference}</div></td><td className="num">{money(r.amount)}</td><td>{money(r.schedule[0].amount)}/month<div className="cell-sub">From {r.schedule[0].month}</div></td><td className="num text-green">{money(r.recovered)}</td><td className="num text-red">{money(r.outstanding)}</td><td><div className="row"><button className="btn sm" onClick={() => setDetail(r)}>Schedule</button>{isAdmin && !r.cancelled && r.recovered === 0 && <button className="btn danger sm" onClick={() => { setCancel(r); setReason('') }}>Cancel</button>}</div></td></tr>)}</tbody>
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
      </div>
      {Number(form.amount) > 0 && <Card title="Recovery preview"><div className="row" style={{ flexWrap: 'wrap' }}>{schedule(form.amount, form.issued_on).map(r => <span className="badge" key={r.month}>{r.month}: {money(r.amount)}</span>)}</div><p className="small muted">20% of the original advance, not 20% of salary. No interest. Recovery may extend if a salary payment is too small or skipped.</p></Card>}
      <button className="btn primary" disabled={busy}>{busy ? 'Saving...' : 'Save advance'}</button>
    </form></Modal>}
    {detail && <Modal title={`${detail.payee} · ${money(detail.amount)} advance`} onClose={() => setDetail(null)}>
      <p className="muted">{detail.notes || 'Recovery schedule'}</p>{detail.cancelled && <p className="text-red">Cancelled: {detail.cancel_reason}</p>}
      <div className="table-wrap"><table className="data"><thead><tr><th>Month</th><th className="num">Scheduled</th><th className="num">Recovered</th><th className="num">Remaining</th></tr></thead><tbody>{detail.schedule.map(r => <tr key={r.month}><td>{r.month}</td><td className="num">{money(r.amount)}</td><td className="num text-green">{money(r.recovered)}</td><td className="num">{money(r.remaining)}</td></tr>)}</tbody></table></div>
    </Modal>}
    {cancel && <Modal title="Cancel incorrect advance" onClose={() => !busy && setCancel(null)}><form className="stack" onSubmit={cancelAdvance}><p>Cancel {money(cancel.amount)} for {cancel.payee}. This corrects the register only; it does not return money from the employee.</p><Field label="Reason" required><input aria-label="Advance cancellation reason" required minLength={3} maxLength={500} value={reason} onChange={e => setReason(e.target.value)} /></Field><button className="btn danger" disabled={busy}>{busy ? 'Cancelling...' : 'Cancel advance'}</button></form></Modal>}
  </div>
}
