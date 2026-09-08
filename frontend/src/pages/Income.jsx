import DateInput from '../components/DateInput'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Card, Empty, Field, Loading, Modal, Pagination, StatCard } from '../components/ui'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../components/Toast'
import api, { errorMessage } from '../lib/api'
import { formatDate, modeLabel, money, toInputDate } from '../lib/format'

const categories = { daycare: 'Additional daycare', special_class: 'Special classes', tuition: 'Tuition', karate: 'Karate', other: 'Other' }
const today = () => toInputDate(new Date())

export default function Income() {
  const { school, canManage, isAdmin } = useAuth()
  const toast = useToast()
  const [year, setYear] = useState(school.academic_year || '2026-27')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [category, setCategory] = useState('')
  const [includeCancelled, setIncludeCancelled] = useState(false)
  const [page, setPage] = useState(1)
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [form, setForm] = useState(null)
  const [cancel, setCancel] = useState(null)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [revision, setRevision] = useState(0)
  const generation = useRef(0)
  const validPeriod = /^\d{4}-\d{2}$/.test(year) && (!from || !to || from <= to)
  const load = useCallback(async () => {
    const current = ++generation.current
    if (!/^\d{4}-\d{2}$/.test(year) || (from && to && from > to)) { setLoading(false); return }
    setLoading(true)
    try {
      const response = await api.get('/api/income', { params: { academic_year: year, date_from: from || undefined,
        date_to: to || undefined, category: category || undefined, include_cancelled: includeCancelled, page, page_size: 25 } })
      if (current === generation.current) setData(response.data)
    } catch (err) {
      if (current === generation.current) { setData(null); toast.error(errorMessage(err)) }
    } finally { if (current === generation.current) setLoading(false) }
  }, [year, from, to, category, includeCancelled, page, revision, toast])
  useEffect(() => { load(); return () => { generation.current++ } }, [load])

  const add = () => setForm({ description: '', category: 'tuition', amount: '', paid_on: today(), payer: '',
    academic_year: school.academic_year || '2026-27', status: 'received', mode: 'cash', reference: '', notes: '' })
  const change = (key, value) => setForm(f => ({ ...f, [key]: value }))
  const save = async e => {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    try {
      if (form.id) await api.put(`/api/income/${form.id}`, form)
      else await api.post('/api/income', form)
      setYear(form.academic_year); setFrom(''); setTo(''); setCategory(''); setPage(1)
      setForm(null); setRevision(v => v + 1)
      toast.success('Additional income saved. Income and profit totals updated.')
    } catch (err) { toast.error(errorMessage(err)) }
    finally { setBusy(false) }
  }
  const cancelIncome = async e => {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    try {
      await api.post(`/api/income/${cancel.id}/cancel`, { reason })
      setCancel(null); setReason(''); setRevision(v => v + 1)
      toast.success('Income entry cancelled. Totals updated.')
    } catch (err) { toast.error(errorMessage(err)) }
    finally { setBusy(false) }
  }

  return <div className="stack">
    <Card title="Additional income" subtitle="Add charges outside the students' existing fee agreements. Daycare or classes already included in an agreed fee already count toward total income." actions={canManage && <button className="btn primary" onClick={add}>+ Add income</button>}>
      <div className="row" style={{ flexWrap: 'wrap' }}>
        <Field label="Academic year"><input aria-label="Academic year filter" value={year} placeholder="2026-27" maxLength={7} onChange={e => { setYear(e.target.value); setPage(1) }} /></Field>
        <Field label="From (optional)"><DateInput aria-label="Income from"  value={from} onChange={e => { setFrom(e.target.value); setPage(1) }} /></Field>
        <Field label="To (optional)"><DateInput aria-label="Income to"  value={to} onChange={e => { setTo(e.target.value); setPage(1) }} /></Field>
        <button className="btn" onClick={() => { setFrom(''); setTo(''); setPage(1) }}>Whole academic year</button>
        <Link className="btn" to="/expenses">View total income & profit</Link>
      </div>
      {!validPeriod && <p className="text-red">Enter an academic year such as 2026-27 and a valid date range.</p>}
    </Card>
    {validPeriod && (loading ? <Loading /> : !data ? <Empty title="Could not load income" action={<button className="btn" onClick={load}>Retry</button>} /> : <>
      <div className="grid cols-3">
        <StatCard icon="₹" label="Additional income" value={money(data.total_amount)} hint="All matching entries, excluding cancelled" />
        <StatCard icon="₹" label="Received" value={money(data.received)} />
        <StatCard icon="₹" label="Expected / not received" value={money(data.expected)} />
      </div>
      <Card title="Income ledger" subtitle="Both received and expected entries contribute to the income forecast. When an expected charge is paid, edit that entry to Received.">
        <div className="row" style={{ marginBottom: 16 }}>
          <Field label="Category"><select aria-label="Income category filter" value={category} onChange={e => { setCategory(e.target.value); setPage(1) }}><option value="">All categories</option>{Object.entries(categories).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></Field>
          <label><input type="checkbox" checked={includeCancelled} onChange={e => { setIncludeCancelled(e.target.checked); setPage(1) }} /> Show cancelled</label>
        </div>
        {!data.items.length ? <Empty title="No additional income yet" hint="Add tuition, karate, special classes or extra daycare charges." /> : <div className="table-wrap"><table className="data">
          <thead><tr><th>Date</th><th>Income</th><th>Category</th><th>Student / payer</th><th>Status</th><th className="num">Amount</th><th>Actions</th></tr></thead>
          <tbody>{data.items.map(item => <tr key={item.id}>
            <td className="nowrap">{formatDate(item.paid_on)}</td><td><div className="strong">{item.description}</div><div className="cell-sub">{item.notes}</div>{item.cancelled && <div className="text-red">Cancelled: {item.cancel_reason}</div>}</td>
            <td>{categories[item.category]}</td><td>{item.payer}</td><td><span className="badge">{item.status === 'expected' ? 'Expected' : 'Received'}</span><div className="cell-sub">{modeLabel(item.mode)} {item.reference}</div></td><td className="num strong">{money(item.amount)}</td>
            <td>{!item.cancelled && <div className="row">{canManage && <button className="btn sm" onClick={() => setForm({ ...item, paid_on: item.paid_on.slice(0, 10) })}>Edit</button>}{isAdmin && <button className="btn sm danger" onClick={() => { setCancel(item); setReason('') }}>Cancel</button>}</div>}</td>
          </tr>)}</tbody>
        </table></div>}
        <Pagination page={page} pageSize={25} total={data.total} onChange={setPage} />
      </Card>
    </>)}
    {form && <Modal title={form.id ? 'Edit income' : 'Add income'} onClose={() => !busy && setForm(null)}>
      <form className="stack" onSubmit={save}>
        <p className="muted">Enter only an extra charge that is outside the student's agreed fee. Existing daycare fee components already count toward agreed income.</p>
        <div className="grid cols-2">
          <Field label="Category" required><select aria-label="Income category" value={form.category} onChange={e => change('category', e.target.value)}>{Object.entries(categories).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></Field>
          <Field label="Amount" required><input aria-label="Income amount" required type="number" min="0.01" max="9999999999.99" step="0.01" value={form.amount} onChange={e => change('amount', e.target.value)} /></Field>
          <Field label="Status"><select aria-label="Income status" value={form.status} onChange={e => change('status', e.target.value)}><option value="received">Received</option><option value="expected">Expected / not received</option></select></Field>
          <Field label="Income date" required hint="Today's date or a previous date; expected income can use a future date."><DateInput aria-label="Income date" required  max={form.status === 'received' ? today() : undefined} value={form.paid_on} onChange={e => change('paid_on', e.target.value)} /></Field>
          <Field label="Academic year" required><input aria-label="Income academic year" required pattern="[0-9]{4}-[0-9]{2}" maxLength={7} value={form.academic_year} onChange={e => change('academic_year', e.target.value)} /></Field>
          <Field label="Student / payer" required><input aria-label="Student or payer" required maxLength={150} value={form.payer} onChange={e => change('payer', e.target.value)} /></Field>
          <Field label="Payment mode"><select aria-label="Income payment mode" value={form.mode} onChange={e => change('mode', e.target.value)}>{['cash', 'upi', 'card', 'cheque', 'bank_transfer'].map(mode => <option key={mode} value={mode}>{modeLabel(mode)}</option>)}</select></Field>
          <Field label="Reference"><input aria-label="Income reference" maxLength={150} value={form.reference} onChange={e => change('reference', e.target.value)} /></Field>
        </div>
        <Field label="Description" required><input aria-label="Income description" required maxLength={250} placeholder="e.g. September karate classes" value={form.description} onChange={e => change('description', e.target.value)} /></Field>
        <Field label="Notes"><textarea aria-label="Income notes" maxLength={2000} value={form.notes} onChange={e => change('notes', e.target.value)} /></Field>
        <button className="btn primary" disabled={busy}>{busy ? 'Saving...' : 'Save income'}</button>
      </form>
    </Modal>}
    {cancel && <Modal title="Cancel income" onClose={() => !busy && setCancel(null)}><form className="stack" onSubmit={cancelIncome}>
      <p>{cancel.description} ({money(cancel.amount)}) will be excluded from income and profit totals. Its record will remain in the ledger.</p>
      <Field label="Reason" required><input aria-label="Income cancellation reason" required minLength={3} maxLength={500} value={reason} onChange={e => setReason(e.target.value)} /></Field>
      <button className="btn danger" disabled={busy}>{busy ? 'Cancelling...' : 'Cancel income'}</button>
    </form></Modal>}
  </div>
}
