import { useId, useState } from 'react'
import { Card, Empty, Modal, StatCard } from './ui'
import { money } from '../lib/format'
import { Link } from 'react-router-dom'

export const expenseCategories = { salary: 'Salaries', activity: 'Activities', function: 'Functions', purchase: 'Goods & items', student_kit: 'Student Kit (uniforms & books)', franchise_marketing: 'Franchise marketing fee', rent: 'Rent', utilities: 'Utilities', other: 'Other' }

export default function FinancialSummary({ summary }) {
  const [showMonthlyActivity, setShowMonthlyActivity] = useState(false)
  const [showExpenseBreakdown, setShowExpenseBreakdown] = useState(false)
  const monthlyActivityId = useId()
  if (!summary) return null
  return <div className="stack">
    <Card title={`Academic-year income & profit · ${summary.academic_year}`} subtitle="The annual forecast stays fixed when you filter the ledger dates. Total income is agreed student fees plus separately recorded additional income.">
    <div className="grid cols-3">
      <StatCard icon="₹" label="Total income" value={<span className="text-green">{money(summary.total_income)}</span>} hint={`${money(summary.agreed_fee_income)} agreed fees + ${money(summary.additional_income)} additional income`} />
      <StatCard icon="₹" label="Total expenses" value={<span className="text-red">{money(summary.total_expenses)}</span>} hint={<><div>{money(summary.paid_expenses ?? summary.total_expenses)} paid + {money(summary.planned_expenses)} planned</div><button type="button" className="btn primary sm" style={{ marginTop: 8 }} onClick={() => setShowExpenseBreakdown(true)}>View expense breakdown</button></>} tone="#fdeceb" />
      <StatCard icon="₹" label={`Projected net ${summary.net_profit < 0 ? 'loss' : 'profit'}`} value={<span className={summary.net_profit < 0 ? 'text-red' : 'text-green'}>{money(Math.abs(summary.net_profit))}</span>} hint="Agreed fees + additional income − paid and planned expenses" tone={summary.net_profit < 0 ? '#fdeceb' : 'var(--brand-soft)'} />
    </div>
    <div className="row" style={{ marginTop: 16, flexWrap: 'wrap' }}><span className="muted">Fees collected so far: {money(summary.fees_collected)}. Collections settle the agreed fees and are not added again.</span><Link className="btn sm" to="/income">Manage additional income</Link></div>
    {summary.by_category.length > 0 && <div className="row" style={{ marginTop: 16, flexWrap: 'wrap' }}>{summary.by_category.map(c => <span className="badge" key={c.key}>{expenseCategories[c.key] || c.key}: {money(c.amount)}</span>)}</div>}
    </Card>
    {showExpenseBreakdown && <Modal title="Total expenses breakdown" subtitle={`Academic year ${summary.academic_year}. Paid and planned expenses, including salary allowances. Cancelled entries are excluded.`} onClose={() => setShowExpenseBreakdown(false)}>
      <div className="table-wrap"><table className="data">
        <thead><tr><th>Category</th><th className="num">Total expenses</th></tr></thead>
        <tbody>{Object.entries(expenseCategories).map(([key, label]) => <tr key={key}><td>{label}</td><td className="num">{money(summary.by_category.find(c => c.key === key)?.amount || 0)}</td></tr>)}</tbody>
        <tfoot><tr><th>Total expenses</th><th className="num">{money(summary.total_expenses)}</th></tr></tfoot>
      </table></div>
    </Modal>}
    <div className="row">
      <button type="button" className="btn primary" aria-expanded={showMonthlyActivity} aria-controls={monthlyActivityId} onClick={() => setShowMonthlyActivity(visible => !visible)}>
        {showMonthlyActivity ? 'Hide monthly activity' : 'Show monthly activity'}
      </button>
    </div>
    <div id={monthlyActivityId} hidden={!showMonthlyActivity}>
    {showMonthlyActivity && <Card title="Monthly activity for selected dates" subtitle={`Expenses in the selected period: ${money(summary.period_expenses)} (${money(summary.period_paid_expenses)} paid + ${money(summary.period_planned_expenses)} planned). Agreed annual fees are not split into monthly income.`}>
      {!summary.by_month.length ? <Empty title="No financial activity in this period" /> : <div className="table-wrap"><table className="data">
        <thead><tr><th>Month</th><th className="num">Fees collected</th><th className="num">Additional income</th><th className="num">Expenses</th><th className="num">Of which planned</th></tr></thead>
        <tbody>{summary.by_month.map(m => <tr key={m.month}><td>{m.month}</td><td className="num">{money(m.collected)}</td><td className="num">{money(m.additional_income)}</td><td className="num">{money(m.expenses)}</td><td className="num">{money(m.planned)}</td></tr>)}</tbody>
      </table></div>}
    </Card>}
    </div>
  </div>
}
