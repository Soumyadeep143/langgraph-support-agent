// Formatting helpers. Every number and date the console shows passes through
// one of these, so a value is never rendered in two different styles.

export function relativeTime(value) {
  if (!value) return '–'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  const seconds = Math.round((Date.now() - date.getTime()) / 1000)
  if (seconds < 45) return 'just now'
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `${minutes} min ago`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours} h ago`
  const days = Math.round(hours / 24)
  if (days < 7) return `${days} d ago`
  return date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

export function compactAge(value) {
  if (!value) return '–'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '–'
  const seconds = Math.max(0, Math.round((Date.now() - date.getTime()) / 1000))
  if (seconds < 60) return `${seconds}s`
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `${minutes}m`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours}h`
  return `${Math.round(hours / 24)}d`
}

export function clockTime(value) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

export function shortDateTime(value) {
  if (!value) return '–'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function duration(ms) {
  const value = Number(ms)
  if (!Number.isFinite(value)) return '–'
  if (value < 1) return `${value.toFixed(2)} ms`
  if (value < 1000) return `${value < 10 ? value.toFixed(1) : Math.round(value)} ms`
  return `${(value / 1000).toFixed(2)} s`
}

export function money(amount, currency = 'USD') {
  const value = Number(amount)
  if (!Number.isFinite(value)) return '–'
  try {
    return value.toLocaleString(undefined, { style: 'currency', currency: currency || 'USD' })
  } catch {
    return `${value.toFixed(2)} ${currency || 'USD'}`
  }
}

export function percent(value, digits = 0) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '–'
  return `${(number * 100).toFixed(digits)}%`
}

export function label(value) {
  if (!value) return '–'
  const text = String(value).replace(/[_-]+/g, ' ').trim()
  return text.charAt(0).toUpperCase() + text.slice(1)
}

export function truncate(text, length = 140) {
  if (!text) return ''
  return text.length > length ? `${text.slice(0, length).trimEnd()}…` : text
}

const STATUS_TONE = {
  resolved: 'accent',
  awaiting_approval: 'warn',
  escalated: 'gate',
  needs_clarification: 'info',
  failed: 'danger',
  unknown: 'default',
}

export function statusTone(status) {
  return STATUS_TONE[status] || 'default'
}

export const STATUS_LABEL = {
  resolved: 'Resolved',
  awaiting_approval: 'Awaiting decision',
  escalated: 'Escalated',
  needs_clarification: 'Needs clarification',
  failed: 'Failed',
}

export function statusLabel(status) {
  return STATUS_LABEL[status] || label(status || 'unknown')
}

export function nodeLabel(nodeId) {
  if (!nodeId) return '–'
  return label(nodeId)
}

export function pluralize(count, singular, plural) {
  return `${count} ${count === 1 ? singular : plural || `${singular}s`}`
}
