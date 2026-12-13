import { expect, test } from '@playwright/test'

// End-to-end coverage for the console. These tests talk to a real API: the
// tickets they create are real graph runs and the approvals they press resume
// real LangGraph threads. Nothing here stubs the backend.

const stamp = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`

async function seedTicket(request, message, threadId) {
  const response = await request.post('/api/tickets', {
    data: { message, thread_id: threadId },
  })
  expect(response.ok(), await response.text()).toBeTruthy()
  return response.json()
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

    await expect(page.getByRole('heading', { name: 'Known limits' })).toBeVisible()
    expect(errors).toEqual([])
  })

  test('a staged refund pauses the graph and approving it issues a refund', async ({ page, request }, testInfo) => {
    // One refund per order: the desktop and mobile projects run against the same
    // API, so they approve different orders.
    const order = testInfo.project.name === 'mobile' ? 'ORD-1009' : 'ORD-1007'
    const threadId = `t-e2e-approve-${stamp()}`
    await seedTicket(request, `I want a refund for ${order}, the item arrived damaged.`, threadId)

    await page.goto(`/#/tickets/${threadId}`)
    await expect(page.getByRole('heading', { name: 'Waiting for a human decision' })).toBeVisible()
    await expect(page.getByText(order).first()).toBeVisible()

    await page.getByPlaceholder('your name').fill('E2E reviewer')
    await page.getByRole('button', { name: 'Approve and execute', exact: true }).click()

    await expect(page.getByText('Approved and executed').first()).toBeVisible()
    await expect(page.getByText(/refund RF-/).first()).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Waiting for a human decision' })).toHaveCount(0)

    // The API agrees, which is the check that matters: the graph really resumed.
    const state = await (await request.get(`/api/tickets/${threadId}`)).json()
    expect(state.status).toBe('resolved')
    expect(state.approval.decision).toBe('approved')
    expect(state.action_result.status).toBe('issued')
  })

  test('rejecting leaves the order untouched and says so', async ({ page, request }, testInfo) => {
    const threadId = `t-e2e-reject-${stamp()}`
    const message =
      testInfo.project.name === 'mobile'
        ? 'Please cancel ORD-1012, I ordered the wrong size.'
        : 'Please refund ORD-1001, I changed my mind about the coffee machine.'
    await seedTicket(request, message, threadId)

    await page.goto(`/#/tickets/${threadId}`)
    await page.getByPlaceholder('your name').fill('E2E reviewer')
    await page.getByRole('button', { name: 'Reject', exact: true }).click()

    await expect(page.getByText('Rejected, nothing executed').first()).toBeVisible()
    const state = await (await request.get(`/api/tickets/${threadId}`)).json()
    expect(state.status).not.toBe('awaiting_approval')
    expect(state.approval.decision).toBe('rejected')
    expect(state.action_result).toBeFalsy()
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

  test('no viewport overflows horizontally', async ({ page }) => {
    const sizes = [
      [360, 800],
      [390, 844],
      [430, 932],
      [768, 1024],
      [1024, 768],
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
