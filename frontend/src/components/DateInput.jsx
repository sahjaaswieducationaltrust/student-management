import { useEffect, useRef, useState } from 'react'

export function displayDate(iso) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || '')
  return match ? `${match[3]}/${match[2]}/${match[1]}` : ''
}

export function parseDate(text) {
  const match = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(text)
  if (!match) return null
  const [, day, month, year] = match
  const d = new Date(0)
  d.setUTCFullYear(Number(year), Number(month) - 1, Number(day))
  if (Number(year) < 1 || d.getUTCFullYear() !== Number(year) || d.getUTCMonth() !== Number(month) - 1 || d.getUTCDate() !== Number(day)) return null
  return `${year}-${month}-${day}`
}

/** Explicit day/month display; parent state and API requests retain ISO dates. */
export default function DateInput({ value = '', onChange, min, max, required, disabled, readOnly,
  style, className = '', name, onBlur, ...props }) {
  const [text, setText] = useState(() => displayDate(value))
  const [touched, setTouched] = useState(false)
  const input = useRef(null)
  const picker = useRef(null)
  const lastEmitted = useRef(value)
  useEffect(() => {
    if (value !== lastEmitted.current) {
      setText(displayDate(value)); setTouched(false)
    }
    lastEmitted.current = value
  }, [value])

  const iso = parseDate(text)
  const error = !text ? (required ? 'Enter a date as DD/MM/YYYY.' : '')
    : !iso ? 'Enter a valid date as DD/MM/YYYY.'
      : min && iso < min ? `Use ${displayDate(min)} or later.`
        : max && iso > max ? `Use ${displayDate(max)} or earlier.` : ''
  useEffect(() => { input.current?.setCustomValidity(error) }, [error])

  const emit = next => {
    lastEmitted.current = next
    onChange?.({ target: { value: next, name }, currentTarget: { value: next, name } })
  }
  const edit = e => {
    const raw = e.target.value
    const digits = raw.replace(/\//g, '')
    const draft = /^\d{0,8}$/.test(digits)
      ? [digits.slice(0, 2), digits.slice(2, 4), digits.slice(4, 8)].filter(Boolean).join('/')
      : raw
    setText(draft); setTouched(false)
    if (!draft) emit('')
    else {
      const parsed = parseDate(draft)
      if (parsed && (!min || parsed >= min) && (!max || parsed <= max)) emit(parsed)
    }
  }
  return <div className={`date-input ${className}`} style={style}>
    <div className="date-input-control">
      <input {...props} ref={input} type="text" inputMode="numeric" autoComplete="off"
        placeholder="DD/MM/YYYY" maxLength={10} value={text} required={required}
        disabled={disabled} readOnly={readOnly} aria-invalid={touched && !!error || undefined}
        onChange={edit} onBlur={e => { setTouched(true); onBlur?.(e) }} />
      <button type="button" className="date-input-button" aria-label={`Choose ${props['aria-label'] || props.title || 'date'}`}
        disabled={disabled || readOnly} onClick={() => {
          if (picker.current?.showPicker) picker.current.showPicker()
          else { picker.current?.focus(); picker.current?.click() }
        }}>
        <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><rect x="3" y="5" width="18" height="16" rx="2" /><path d="M7 2v6M17 2v6M3 11h18" /></svg>
      </button>
      <input ref={picker} className="date-input-picker" type="date" aria-hidden="true" tabIndex={-1}
        value={value || ''} min={min} max={max} disabled={disabled || readOnly}
        onChange={e => { setText(displayDate(e.target.value)); setTouched(false); emit(e.target.value) }} />
      {name && <input type="hidden" name={name} value={value || ''} />}
    </div>
    {touched && error && <span className="help text-red" role="alert">{error}</span>}
  </div>
}
