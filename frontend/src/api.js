// Same-origin by default: the deployment proxies /api/* to the Render API
// (see vercel.json), so the browser never makes a cross-origin request.
const RAW_BASE = import.meta.env.VITE_API_BASE_URL || '/api'
export const API_BASE = RAW_BASE.replace(/\/$/, '')
export const UPSTREAM = 'https://langgraph-support-agent.onrender.com'

export class ApiError extends Error {
  constructor(message, { status = 0, code = 'request_failed', payload = null } = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.payload = payload
  }
}

async function request(path, { method = 'GET', body, timeout = 45000 } = {}) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeout)
  let response
  try {
    response = await fetch(API_BASE + path, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    })
  } catch (error) {
    clearTimeout(timer)
    if (error.name === 'AbortError') {
      throw new ApiError('The request timed out. The API may be waking up; try again.', { code: 'timeout' })
    }
    throw new ApiError(`Cannot reach the API at ${API_BASE}.`, { code: 'network_error' })
  }
  clearTimeout(timer)

  const text = await response.text()
  let payload = null
  if (text) {
    try {
      payload = JSON.parse(text)
    } catch {
      payload = { detail: text }
    }
  }
  if (!response.ok) {
    const detail = payload?.detail
    const message =
      (typeof detail === 'string' ? detail : null) ||
      (Array.isArray(detail) ? detail.map((d) => d.msg).join('; ') : null) ||
      payload?.error?.message ||
      `Request failed with status ${response.status}`
    throw new ApiError(message, {
      status: response.status,
      code: payload?.error?.code || `http_${response.status}`,
      payload,
    })
  }
  return payload
}

export const api = {
  health: () => request('/health', { timeout: 30000 }),
  tools: () => request('/tools'),
  graph: () => request('/graph'),
  listTickets: ({ limit = 60, status = null } = {}) => {
    const params = new URLSearchParams({ limit: String(limit) })
    if (status) params.set('status', status)
    return request(`/tickets?${params.toString()}`, { timeout: 30000 })
  },
  submitTicket: (payload) => request('/tickets', { method: 'POST', body: payload, timeout: 60000 }),
  decide: (threadId, payload) =>
    request(`/tickets/${encodeURIComponent(threadId)}/approval`, { method: 'POST', body: payload, timeout: 60000 }),
  ticket: (threadId) => request(`/tickets/${encodeURIComponent(threadId)}`),
}
