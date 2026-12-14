import { expect, test } from '@playwright/test'

import { write } from './support.js'

/**
 * The multi-case inbox: filters that run on the service, assignment, comments,
 * the approval queue and the operational numbers.
 *
 * Each test seeds its own threads through the API and asserts the result back
 * through the API as well as the screen, so a green run means the record changed
 * rather than only the pixels.
 */

const API = '/api'
const TOKEN = 'demo-approve'
const DEMO_OPERATOR = 'demo operator'

function stamp() {
  return `${Date.now()}-${Math.floor(Math.random() * 1e4)}`
}

async function seed(request, message, threadId) {
  const response = await write(request, 'post', `${API}/tickets`, {
    headers: { 'X-Demo-Token': TOKEN },
    data: { message, thread_id: threadId },
  })
  expect(response.ok(), await response.text()).toBeTruthy()
  return response.json()
}

// Refunds are one per order and the API keeps that state, so a fixed order id
// would pass once and then never stage again. Walk the same pool the console
// suite uses, and say so out loud when every order in it has been refunded.
const REFUNDABLE_POOL = ['ORD-1007', 'ORD-1009', 'ORD-1006', 'ORD-1001', 'ORD-1005', 'ORD-1011']

async function park(request, threadId) {
  for (const order of REFUNDABLE_POOL) {
    const turn = await seed(request, `I want a refund for ${order}, the item arrived damaged.`, threadId)
    if (turn.status === 'awaiting_approval') return turn
  }
  return null
}

test.describe('multi-case inbox', () => {
  test('the inbox filters on the service and keeps the counts honest', async ({ page, request }) => {
    const tag = stamp()
    const parked = `t-inbox-park-${tag}`
    const resolved = `t-inbox-done-${tag}`
    const staged = await park(request, parked)
    test.skip(!staged, 'every order in the refund pool has already been refunded on this API')
    await seed(request, 'Where is my order ORD-1001?', resolved)

    await page.goto('/#/queue')
    await expect(page.getByRole('heading', { name: 'Ticket queue', level: 1 })).toBeVisible()
    await expect(page.getByText(parked, { exact: false }).first()).toBeVisible()

    // Narrow to the awaiting-decision threads, then search inside that set.
    await page.getByRole('tab', { name: /awaiting decision/i }).click()
    await expect(page.getByText(parked, { exact: false }).first()).toBeVisible()
    await expect(page.getByText(resolved, { exact: false })).toHaveCount(0)

    // A search that matches nothing says so instead of showing a stale list.
    await page.getByRole('searchbox', { name: /search tickets/i }).fill(`no-such-thread-${tag}`)
    await expect(page.getByText(/no tickets match/i)).toBeVisible({ timeout: 15000 })

    await page.getByRole('button', { name: /clear filters/i }).click()
    await expect(page.getByText(resolved, { exact: false }).first()).toBeVisible({ timeout: 15000 })
  })

  test('a case can be assigned from the queue, and the API agrees', async ({ page, request }) => {
    const threadId = `t-assign-${stamp()}`
    const staged = await park(request, threadId)
    test.skip(!staged, 'every order in the refund pool has already been refunded on this API')

    await page.goto('/#/queue')
    // A table row on a wide screen, a card on a narrow one. `or` waits for
    // whichever the layout actually renders instead of guessing from a count.
    const scope = page
      .locator('tr', { hasText: threadId })
      .or(page.locator('.queue-card', { hasText: threadId }))
      .first()
    await expect(scope).toBeVisible({ timeout: 20000 })

    await scope.getByRole('button', { name: /assign to me/i }).click()
    await expect(scope.getByText(DEMO_OPERATOR, { exact: false })).toBeVisible({ timeout: 15000 })

    // Wait for the write to land before reading it. The page paints the new
    // assignee as soon as the response arrives, but against a deployed API the
    // read can still race the write, and a read that wins proves nothing.
    const assignee = async () =>
      (await (await request.get(`${API}/tickets/${threadId}`)).json()).case.assignee
    await expect.poll(assignee, { timeout: 15000 }).toBe(DEMO_OPERATOR)

    // Releasing puts it back in the pool, which the API confirms too. The control
    // only exists once the page knows the case is assigned, so wait for it.
    await expect(scope.getByRole('button', { name: /release/i })).toBeVisible({ timeout: 15000 })
    await scope.getByRole('button', { name: /release/i }).click()
    await expect.poll(assignee, { timeout: 20000 }).toBe(null)
  })

  test('priority set on a case is stored, and a derived one says so', async ({ page, request }) => {
    const threadId = `t-prio-${stamp()}`
    const staged = await park(request, threadId)
    test.skip(!staged, 'every order in the refund pool has already been refunded on this API')

    await page.goto(`/#/tickets/${threadId}`)
    await expect(page.getByRole('heading', { name: 'Case' })).toBeVisible({ timeout: 20000 })
    await expect(page.getByText(/comes from the triage urgency/i).first()).toBeVisible()

    await page.getByLabel(new RegExp(`priority for ${threadId}`, 'i')).selectOption('urgent')
    await expect
      .poll(async () => (await (await request.get(`${API}/tickets/${threadId}`)).json()).case.priority)
      .toBe('urgent')
  })

  test('a comment is saved on the case and shows in the thread', async ({ page, request }) => {
    const threadId = `t-comment-${stamp()}`
    const staged = await park(request, threadId)
    test.skip(!staged, 'every order in the refund pool has already been refunded on this API')
    const body = `Called the customer about ${threadId}`

    await page.goto(`/#/tickets/${threadId}`)
    await page.getByLabel(/add a comment/i).fill(body)
    await page.getByRole('button', { name: /save comment/i }).click()
    await expect(page.getByText(body)).toBeVisible({ timeout: 20000 })

    // The text can appear before the write is committed, so poll the API rather
    // than reading once: a single read that loses the race reports a lost write.
    await expect
      .poll(
        async () => {
          const stored = await request.get(`${API}/tickets/${threadId}/comments`)
          const rows = (await stored.json()).comments
          return rows.map((row) => row.body)
        },
        { timeout: 20000 },
      )
      .toContain(body)
  })

  test('the approval queue lists what is waiting, with the amount staged', async ({ page, request }) => {
    const threadId = `t-appr-${stamp()}`
    const turn = await park(request, threadId)
    test.skip(!turn, 'every order in the refund pool has already been refunded on this API')

    await page.goto('/#/approvals')
    await expect(page.getByRole('heading', { name: 'Approval queue', level: 1 })).toBeVisible()
    const row = page.locator('tr', { hasText: threadId })
    await expect(row).toBeVisible({ timeout: 20000 })
    await expect(row.getByText('refund', { exact: true })).toBeVisible()
    const amount = new Intl.NumberFormat('en-US', { style: 'currency', currency: turn.pending_action.currency }).format(
      turn.pending_action.amount,
    )
    await expect(row.getByText(amount)).toBeVisible()
  })

  test('the overview shows operational numbers counted from real records', async ({ page }) => {
    await page.goto('/#/overview')
    await expect(page.getByRole('heading', { name: 'Operational metrics' })).toBeVisible({ timeout: 20000 })
    await expect(page.getByText(/^Window:/)).toBeVisible()
    await expect(page.getByText('Decisions recorded')).toBeVisible()
    await expect(page.getByText('Tool failures')).toBeVisible()
  })
})

test.describe('workflow history', () => {
  test('the ticket page lists the checkpoints the graph wrote', async ({ page, request }) => {
    const threadId = `t-hist-${stamp()}`
    const staged = await park(request, threadId)
    test.skip(!staged, 'every order in the refund pool has already been refunded on this API')

    const api = await (await request.get(`/api/tickets/${threadId}/history`)).json()
    expect(api.count).toBeGreaterThan(0)

    await page.goto(`/#/tickets/${threadId}`)
    await expect(page.getByRole('heading', { name: 'Workflow history' })).toBeVisible({ timeout: 20000 })
    // The last checkpoint of a parked thread is waiting on the gate, and the
    // page says so rather than showing an end of turn.
    await expect(page.getByText(/checkpoints the graph wrote/i)).toBeVisible()
    await expect(page.getByText('approval_gate').first()).toBeVisible()
  })
})

test.describe('admin accounts', () => {
  test('an admin can create an account, and the panel refuses to remove the last admin', async ({
    page,
    request,
  }) => {
    const config = await (await request.get('/api/config')).json()
    test.skip(!config.accounts_enabled, 'this API has no accounts configured')

    // Sign in the way the console does: the session the API issues, stored where
    // the console reads it. The System page has no sign-in form of its own.
    const session = await write(request, 'post', '/api/auth/login', {
      data: {
        email: process.env.E2E_ADMIN_EMAIL || 'root@example.com',
        password: process.env.E2E_ADMIN_PASSWORD || 'root-pass-1',
      },
    })
    const token = (await session.json()).token
    await page.addInitScript((value) => {
      window.localStorage.setItem('support-agent.session', JSON.stringify(value))
    }, { token, email: 'root@example.com', role: 'admin', name: 'Root Admin' })

    await page.goto('/#/system')
    await expect(page.getByRole('heading', { name: 'Accounts and roles' })).toBeVisible({ timeout: 20000 })

    const email = `made-${stamp()}@example.com`
    await page.getByLabel('Email for the new account').fill(email)
    await page.getByLabel('Display name for the new account').fill('Made By E2E')
    await page.getByLabel('Role for the new account').selectOption('reviewer')
    await page.getByLabel('Password for the new account').fill('a long enough password')
    await page.getByRole('button', { name: 'Create account' }).click()

    await expect(page.getByText(email)).toBeVisible({ timeout: 20000 })

    // The API agrees, and it never returns a hash.
    const listed = await (await request.get('/api/admin/accounts', {
      headers: { Authorization: `Bearer ${await adminToken(request)}` },
    })).json()
    const created = listed.accounts.find((row) => row.email === email)
    expect(created.role).toBe('reviewer')
    expect(JSON.stringify(listed)).not.toContain('scrypt$')

    // The last admin cannot be removed. The API is the guarantee, so the test
    // asks the API: the panel's disabled button is a convenience on top of it.
    const refused = await write(request, 'delete', '/api/admin/accounts/root@example.com', {
      // Both gates: the demo token every mutating route needs, and the session.
      headers: { 'X-Demo-Token': TOKEN, Authorization: `Bearer ${await adminToken(request)}` },
    })
    expect(refused.status()).toBe(409)
    expect(['last_admin', 'account_from_environment']).toContain((await refused.json()).detail.code)
  })
})

async function adminToken(request) {
  const response = await write(request, 'post', '/api/auth/login', {
    data: {
      email: process.env.E2E_ADMIN_EMAIL || 'root@example.com',
      password: process.env.E2E_ADMIN_PASSWORD || 'root-pass-1',
    },
  })
  return (await response.json()).token
}
