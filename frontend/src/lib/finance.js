export function academicPeriod(school = {}) {
  const year = Number((school.academic_year || '2026-27').split('-')[0])
  return {
    from: school.finance_date_from || `${year}-06-01`,
    to: school.finance_date_to || `${year + 1}-05-31`,
  }
}
