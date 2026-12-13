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

// The routes that change state need the demo token. It is public on purpose
// (GET /config serves it, the System page prints it), so this is a gate against
// drive-by and cross-site writes, not authentication.
let configPromise = null
let demoToken = null
let deploymentConfig = null

export async function config() {
  return loadConfig()
}

async function loadConfig() {
  if (deploymentConfig) return deploymentConfig
  if (!configPromise) {
    configPromise = request('/config', { timeout: 20000 })
      .then((config) => {
        deploymentConfig = config
        demoToken = config?.demo_token || ''
        return config
      })
      .catch((error) => {
        configPromise = null
        throw error
      })
  }
  return configPromise
}

async function request(path, { method = 'GET', body, timeout = 45000, headers = {} } = {}) {
  const finalHeaders = { ...(body ? { 'Content-Type': 'application/json' } : {}), ...headers }
  // The signed-in session and the operator token go on every request, reads
  // included: an admin-only list is a GET, and a read that silently forgets who
  // is asking answers 401 to a signed-in admin.
  const stored = window.localStorage.getItem('support-agent.session')
  if (stored) {
    try {
      const session = JSON.parse(stored)
      if (session?.token) finalHeaders['Authorization'] = `Bearer ${session.token}`
    } catch {
      /* a corrupt session is simply not sent */
    }
  }
  if (method !== 'GET') {
    try {
      const config = await loadConfig()
      if (config?.demo_token) finalHeaders['X-Demo-Token'] = config.demo_token
      // The operator token is the permission check in front of an approval. On
      // this public demo /config serves one so a visitor can try the gate; a
      // private deployment does not, and the API answers 401 without it.
      if (config?.operator_token) finalHeaders['X-Operator-Token'] = config.operator_token
    } catch {
      /* the request itself will surface the failure */
    }
  }

  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeout)
  let response
  try {
    response = await fetch(API_BASE + path, {
      method,
      headers: Object.keys(finalHeaders).length ? finalHeaders : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    })
  } catch (error) {
    clearTimeout(timer)
    if (error.name === 'AbortError') {
      throw new ApiError(
        'The API did not answer in time. It runs on a free Render instance that sleeps after 15 minutes ' +
          'without traffic and can take about a minute to wake. Nothing was lost; try again.',
        { code: 'timeout' },
      )
    }
    throw new ApiError(
      `Cannot reach the API at ${API_BASE}. It runs on a free Render instance, so a first request can take ` +
        'about a minute while the instance wakes.',
      { code: 'network_error' },
    )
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
      (detail && typeof detail === 'object' && !Array.isArray(detail) ? detail.message : null) ||
      (Array.isArray(detail) ? detail.map((item) => item.msg).join('; ') : null) ||
      payload?.error?.message ||
      `Request failed with status ${response.status}`
    const code =
      (detail && typeof detail === 'object' && !Array.isArray(detail) ? detail.code : null) ||
      payload?.error?.code ||
      `http_${response.status}`
    throw new ApiError(message, { status: response.status, code, payload })
  }
  return payload
}

function newIdempotencyKey() {
  try {
    if (typeof crypto !== 'undefined' && crypto.randomUUID) return crypto.randomUUID()
  } catch {
    /* fall through */
  }
  return `key-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
}

export const api = {
  health: () => request('/health', { timeout: 30000 }),
  config: () => loadConfig(),
  login: (email, password) =>
    request('/auth/login', { method: 'POST', body: { email, password }, timeout: 20000 }),
  deploymentConfig: () => loadConfig(),
  tools: () => request('/tools'),
  graph: () => request('/graph'),
  listTickets: ({ limit = 60, status = null } = {}) => {
    const params = new URLSearchParams({ limit: String(limit) })
    if (status) params.set('status', status)
    return request(`/tickets?${params.toString()}`, { timeout: 30000 })
  },
  // The inbox: filters, search and sort run on the service so they cover the
  // whole queue, and the response carries the facet counts the filter bar shows.
  inbox: ({ limit = 200, status = null, priority = null, assignee = null, q = null, sort = 'updated' } = {}) => {
    const params = new URLSearchParams({ limit: String(limit), sort })
    if (status) params.set('status', status)
    if (priority) params.set('priority', priority)
    if (assignee) params.set('assignee', assignee)
    if (q) params.set('q', q)
    return request(`/tickets?${params.toString()}`, { timeout: 30000 })
  },
  assignCase: (threadId, payload) =>
    request(`/tickets/${encodeURIComponent(threadId)}/case`, {
      method: 'PATCH',
      body: payload,
      timeout: 30000,
    }),
  comments: (threadId, limit = 100) =>
    request(`/tickets/${encodeURIComponent(threadId)}/comments?limit=${limit}`, { timeout: 30000 }),
  addComment: (threadId, payload) =>
    request(`/tickets/${encodeURIComponent(threadId)}/comments`, {
      method: 'POST',
      body: payload,
      timeout: 30000,
    }),
  approvalQueue: ({ limit = 50, overdueOnly = false } = {}) =>
    request(`/queue/approvals?limit=${limit}&overdue_only=${overdueOnly}`, { timeout: 30000 }),
  metrics: () => request('/metrics', { timeout: 30000 }),
  // Admin account management. Every one of these needs the admin role; the API
  // answers 403 for anyone else, and the console does not render the panel.
  adminAccounts: () => request('/admin/accounts', { timeout: 30000 }),
  createAccount: (payload) =>
    request('/admin/accounts', { method: 'POST', body: payload, timeout: 30000 }),
  updateAccount: (email, payload) =>
    request(`/admin/accounts/${encodeURIComponent(email)}`, {
      method: 'PATCH',
      body: payload,
      timeout: 30000,
    }),
  setAccountPassword: (email, password) =>
    request(`/admin/accounts/${encodeURIComponent(email)}/password`, {
      method: 'POST',
      body: { password },
      timeout: 30000,
    }),
  deleteAccount: (email) =>
    request(`/admin/accounts/${encodeURIComponent(email)}`, { method: 'DELETE', timeout: 30000 }),
  history: (threadId, limit = 100) =>
    request(`/tickets/${encodeURIComponent(threadId)}/history?limit=${limit}`, { timeout: 30000 }),
  submitTicket: (payload) => request('/tickets', { method: 'POST', body: payload, timeout: 60000 }),
  decide: (threadId, payload) =>
    request(`/tickets/${encodeURIComponent(threadId)}/approval`, {
      method: 'POST',
      body: payload,
      timeout: 60000,
      headers: { 'Idempotency-Key': payload.idempotency_key || newIdempotencyKey() },
    }),
  ticket: (threadId) => request(`/tickets/${encodeURIComponent(threadId)}`),
  escalate: (threadId, payload) =>
    request(`/tickets/${encodeURIComponent(threadId)}/escalate`, {
      method: 'POST',
      body: payload,
      timeout: 45000,
    }),
  audit: (threadId, limit = 20) =>
    request(`/audit?limit=${limit}&thread_id=${encodeURIComponent(threadId)}`, { timeout: 20000 }),
}

export { newIdempotencyKey }
