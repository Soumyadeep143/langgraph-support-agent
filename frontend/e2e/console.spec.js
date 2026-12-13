import { expect, test } from '@playwright/test'

// End-to-end coverage for the console. These tests talk to a real API: the
// tickets they create are real graph runs and the approvals they press resume
// real LangGraph threads. Nothing here stubs the backend.

const stamp = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`

// The write routes need the demo token, which the console reads from /config.
// The tests do the same thing rather than assuming the routes are open.
async function demoHeaders(request) {
  const config = await (await request.get('/api/config')).json()
  return config.demo_token ? { 'X-Demo-Token': config.demo_token } : {}
}

async function seedTicket(request, message, threadId) {
  const headers = await demoHeaders(request)
  // The Render service is on a free instance and sleeps when idle, so the
  // first call after a quiet spell can come back 502/503 through the proxy
  // while it wakes. That is a real condition to wait out, not a pass.
  for (let attempt = 1; attempt <= 3; attempt += 1) {
    const response = await request.post('/api/tickets', { data: { message, thread_id: threadId }, headers })
    if ([502, 503, 504].includes(response.status()) && attempt < 3) {
      await new Promise((resolve) => setTimeout(resolve, 5000))
      continue
    }
    expect(response.ok(), await response.text()).toBeTruthy()
    return response.json()
  }
  throw new Error('the API never woke up')
}

// Refunds are one-per-order and the production API keeps its state, so the
// approve test walks a pool of orders until it finds one that still stages a
// refund. If none do, the test says so instead of pretending to pass.
const REFUNDABLE_POOL = ['ORD-1007', 'ORD-1009', 'ORD-1006', 'ORD-1001', 'ORD-1005', 'ORD-1011']

async function seedStagedRefund(request, threadId) {
  for (const order of REFUNDABLE_POOL) {
    const turn = await seedTicket(request, `I want a refund for ${order}, the item arrived damaged.`, threadId)
    if (turn.status === 'awaiting_approval') return { order, turn }
  }
  return null
}

test.describe('console', () => {
  test('overview states the triage mode and renders real queue counts', async ({ page, request }) => {
    await seedTicket(request, 'Where is my order ORD-1001?', `t-e2e-${stamp()}`)
    await page.goto('/#/overview')

    await expect(page.getByRole('heading', { name: 'Operations overview', level: 1 })).toBeVisible()
    // The honest disclosure is a product requirement: it must never be removed.
    await expect(page.getByText('Deterministic stub mode')).toBeVisible()
    await expect(page.getByText('Tickets in queue')).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Status mix' })).toBeVisible()
  })

  test('every section is reachable and renders without console errors', async ({ page }) => {
    const errors = []
    page.on('pageerror', (error) => errors.push(String(error)))
    page.on('console', (message) => {
      if (message.type() === 'error') errors.push(message.text())
    })

    await page.goto('/#/overview')
    await expect(page.getByRole('heading', { level: 1 })).toContainText('Operations overview')

    for (const [hash, heading] of [
      ['/#/queue', 'Ticket queue'],
      ['/#/workflow', 'Workflow'],
      ['/#/system', 'System'],
    ]) {
      await page.goto(hash)
      await expect(page.getByRole('heading', { name: heading, level: 1 })).toBeVisible()
    }

    // Renamed on purpose when the card became 'What this doesn't do yet'.
    await expect(page.getByRole('heading', { name: /what this doesn't do yet/i })).toBeVisible()
    expect(errors).toEqual([])
  })

  test('a staged refund pauses the graph and approving it issues a refund', async ({ page, request }, testInfo) => {
    const threadId = `t-e2e-approve-${testInfo.project.name}-${stamp()}`
    const seeded = await seedStagedRefund(request, threadId)
    test.skip(!seeded, 'every order in the pool has already been refunded on this API')
    const order = seeded.order

    await page.goto(`/#/tickets/${threadId}`)
    await expect(page.getByRole('heading', { name: 'Waiting for a human decision' })).toBeVisible()
    await expect(page.getByText(order).first()).toBeVisible()

    await page.getByPlaceholder('your name').fill('E2E reviewer')
    await page.getByRole('button', { name: 'Approve and execute', exact: true }).click()

    // The banner now says what actually happened: recorded locally, no provider called.
    await expect(page.getByText(/Approved, and recorded in this deployment only/i).first()).toBeVisible()
    await expect(page.getByText(/refund RF-/).first()).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Waiting for a human decision' })).toHaveCount(0)

    // The API agrees, which is the check that matters: the graph really resumed.
    const state = await (await request.get(`/api/tickets/${threadId}`)).json()
    expect(state.status).toBe('resolved')
    expect(state.approval.decision).toBe('approved')
    expect(state.action_result.status).toBe('issued')
  })

  test('rejecting leaves the order untouched and says so', async ({ page, request }, testInfo) => {
    const threadId = `t-e2e-reject-${testInfo.project.name}-${stamp()}`
    // A rejection does not consume an order's refund eligibility, so this can
    // reuse the same pool the approve test walks.
    const seeded = await seedStagedRefund(request, threadId)
    test.skip(!seeded, 'every order in the pool has already been refunded on this API')

    await page.goto(`/#/tickets/${threadId}`)
    await page.getByPlaceholder('your name').fill('E2E reviewer')
    await page.getByRole('button', { name: 'Reject', exact: true }).click()

    await expect(page.getByText('Rejected, nothing executed').first()).toBeVisible()
    const state = await (await request.get(`/api/tickets/${threadId}`)).json()
    expect(state.status).not.toBe('awaiting_approval')
    expect(state.approval.decision).toBe('rejected')
    expect(state.action_result).toBeFalsy()
  })

  test('handing a stuck approval to a person does not decide it', async ({ page, request }, testInfo) => {
    const threadId = `t-e2e-esc-${stamp()}`
    const seeded = await seedStagedRefund(request, threadId)
    test.skip(!seeded, 'no order in the pool still stages a refund, so there is nothing to hand off')
    testInfo.annotations.push({ type: 'order', description: seeded.order })

    await page.goto(`/#/tickets/${threadId}`)

    const handOff = page.getByRole('button', { name: /hand this to a person/i })
    await expect(handOff).toBeVisible()
    await handOff.click()

    await expect(page.getByText(/handed off/i).first()).toBeVisible()

    // The hand-off must not decide anything: the thread is still waiting, and
    // the escalation is a record in the audit log, not an approval.
    const after = await (await request.get(`/api/tickets/${threadId}`)).json()
    expect(after.status).toBe('awaiting_approval')
    expect(after.pending_action?.order_id).toBe(seeded.order)
    expect(after.escalation).toBeTruthy()

    const audit = await (await request.get(`/api/audit?thread_id=${threadId}`)).json()
    expect(audit.rows.some((row) => row.event === 'approval_escalated')).toBeTruthy()
    expect(audit.rows.some((row) => row.event === 'approval_decision')).toBeFalsy()
  })

  test('the trace shows the nodes the graph visited, with timings', async ({ page, request }) => {
    const threadId = `t-e2e-trace-${stamp()}`
    const turn = await seedTicket(request, 'I want a refund for ORD-1007, the lamp arrived damaged.', threadId)

    await page.goto(`/#/tickets/${threadId}`)
    await expect(page.getByRole('heading', { name: 'Execution trace' })).toBeVisible()
    // every node in the API's trace is rendered, in order
    for (const node of turn.trace) {
      await expect(page.locator(`.trace-node:text-is("${node}")`).first()).toBeVisible()
    }
    await expect(page.getByText(/nodes ·/).first()).toBeVisible()
  })

  test('no viewport overflows horizontally', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name === 'mobile', 'the 12-viewport matrix runs once')

    const sizes = [
      [320, 568],
      [360, 800],
      [375, 812],
      [390, 844],
      [430, 932],
      [600, 960],
      [768, 1024],
      [1024, 768],
      [1280, 800],
      [1366, 768],
      [1440, 900],
      [1920, 1080],
    ]
    for (const [width, height] of sizes) {
      await page.setViewportSize({ width, height })
      for (const path of ['/#/overview', '/#/queue', '/#/workflow', '/#/system']) {
        await page.goto(path)
        await page.waitForLoadState('networkidle')
        const overflow = await page.evaluate(
          () => document.documentElement.scrollWidth - window.innerWidth,
        )
        expect(overflow, `${path} overflows at ${width}x${height}`).toBeLessThanOrEqual(1)
      }
    }
  })

  test('the primary controls have accessible names and one main landmark', async ({ page }) => {
    await page.goto('/#/queue')
    await expect(page.getByRole('main')).toHaveCount(1)
    await expect(page.getByRole('navigation').first()).toBeVisible()

    const unnamed = await page.evaluate(() =>
      [...document.querySelectorAll('button')]
        .filter((button) => {
          const text = (button.innerText || '').trim()
          return !text && !button.getAttribute('aria-label') && !button.getAttribute('title')
        })
        .map((button) => button.className),
    )
    expect(unnamed).toEqual([])
  })
})
