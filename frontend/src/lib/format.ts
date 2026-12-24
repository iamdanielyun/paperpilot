/**
 * Formatting helpers.
 *
 * Money arrives from the API as a string so no precision is lost in transit;
 * these functions are the only place it becomes a Number, and only for
 * display. Nothing in this app does arithmetic on money in the browser.
 */

const usd = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  maximumFractionDigits: 2,
})

const usdPrecise = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  minimumFractionDigits: 2,
  maximumFractionDigits: 4,
})

export function money(value: string | number | null | undefined, precise = false): string {
  if (value === null || value === undefined || value === '') return '—'
  const n = Number(value)
  if (Number.isNaN(n)) return '—'
  return precise ? usdPrecise.format(n) : usd.format(n)
}

export function percent(value: string | number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || value === '') return '—'
  const n = Number(value)
  if (Number.isNaN(n)) return '—'
  return `${n >= 0 ? '' : ''}${n.toFixed(digits)}%`
}

export function ratioAsPercent(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined) return '—'
  return `${(value * 100).toFixed(digits)}%`
}

export function signClass(value: string | number | null | undefined): string {
  const n = Number(value ?? 0)
  if (Number.isNaN(n) || n === 0) return 'text-slate-300'
  return n > 0 ? 'text-[color:var(--color-up)]' : 'text-[color:var(--color-down)]'
}

export function signed(value: string | number | null | undefined, formatter = money): string {
  const n = Number(value ?? 0)
  const body = formatter(value)
  if (Number.isNaN(n) || n <= 0) return body
  return `+${body}`
}

export function dateTime(value: string | null | undefined): string {
  if (!value) return '—'
  return new Date(value).toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function date(value: string | null | undefined): string {
  if (!value) return '—'
  return new Date(value).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

export function duration(ms: number): string {
  if (ms < 1000) return `${ms} ms`
  return `${(ms / 1000).toFixed(1)} s`
}

export function titleCase(value: string): string {
  return value
    .split('_')
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(' ')
}
