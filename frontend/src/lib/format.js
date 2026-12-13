export function relativeTime(value) {
  if (!value) return '–'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  const seconds = Math.round((Date.now() - date.getTime()) / 1000)
  if (seconds < 60) return 'just now'
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `${minutes} min ago`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours} h ago`
  return date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

export function timeOfDay(value) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

export function money(amount, currency = 'USD') {
  const value = Number(amount)
  if (!Number.isFinite(value)) return '–'
  try {
    return value.toLocaleString(undefined, { style: 'currency', currency })
  } catch {
    return `${value.toFixed(2)} ${currency}`
  }
}

export function percent(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '–'
  return `${Math.round(number * 100)}%`
}

export function label(value) {
  if (!value) return '–'
  return String(value).replace(/_/g, ' ')
}

export function truncate(text, length = 140) {
  if (!text) return ''
  return text.length > length ? `${text.slice(0, length).trimEnd()}…` : text
}
