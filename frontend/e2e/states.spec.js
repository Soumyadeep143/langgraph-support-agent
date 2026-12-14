import { expect, test } from '@playwright/test'

import { write } from './support.js'

// Unreachable, slow and empty must look like three different things.
//
// A stranger who opens this on a sleeping free instance used to get skeletons
// and zeros, and "0 threads" reads as an empty product rather than an
// unreachable service. These tests force each condition in the browser instead
// of describing it, so the claim is measured rather than asserted in prose.

const OVERVIEW = '/#/overview'

test('unreachable API says so and shows no invented zero', async ({ page }) => {
  await page.route('**/api/**', (route) => route.abort('failed'))
  await page.goto(OVERVIEW)

  await expect(page.getByRole('heading', { name: /can't reach/i })).toBeVisible()
  await expect(page.getByRole('button', { name: /try again/i })).toBeVisible()

  // The lie this replaces: a zero count presented as if the service had answered.
  await expect(page.getByText(/threads in the checkpointer/i)).toHaveCount(0)
  await expect(page.getByText(/0\s+threads/i)).toHaveCount(0)
})

test('a slow API says it is waiting, not that the queue is empty', async ({ page }) => {
  await page.route('**/api/**', async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 7000))
    await route.continue()
  })
  await page.goto(OVERVIEW)

  await expect(page.getByRole('heading', { name: /waiting for .* to wake up/i })).toBeVisible({ timeout: 20000 })
  await expect(page.getByText(/threads in the checkpointer/i)).toHaveCount(0)
})

test('a genuinely empty queue says it is empty, and offers the first ticket', async ({ page }) => {
  await page.route('**/api/tickets**', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ count: 0, tickets: [] }) }),
  )
  await page.goto(OVERVIEW)

  await expect(page.getByRole('heading', { name: /the queue is empty/i })).toBeVisible()
  await expect(page.getByRole('button', { name: /send the first ticket/i })).toBeVisible()
  await expect(page.getByRole('heading', { name: /can't reach/i })).toHaveCount(0)
})

test('retry after an outage reads the service again and shows real data', async ({ page, request }) => {
  // Warm the free instance first, through the request fixture rather than the
  // page, so this test measures the retry and not a 40 second cold start.
  await request.get('/api/health', { timeout: 90000 }).catch(() => null)

  await page.route('**/api/**', (route) => route.abort('failed'))
  await page.goto(OVERVIEW)
  await expect(page.getByRole('heading', { name: /can't reach/i })).toBeVisible()

  await page.unroute('**/api/**')
  await page.getByRole('button', { name: /try again/i }).click()

  await expect(page.getByRole('heading', { name: 'Operations overview' })).toBeVisible()
  // Either a real count or a real empty state is fine here; what must be gone
  // is the unreachable panel and its "no data" claim.
  await expect(page.getByText(/threads in the checkpointer|the queue is empty/i).first()).toBeVisible({ timeout: 20000 })
  await expect(page.getByRole('heading', { name: /can't reach/i })).toHaveCount(0)
})

test('the queue page draws the same three states', async ({ page }) => {
  await page.route('**/api/**', (route) => route.abort('failed'))
  await page.goto('/#/queue')
  await expect(page.getByRole('heading', { name: /can't reach/i })).toBeVisible()

  await page.unroute('**/api/**')
  await page.route('**/api/tickets**', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ count: 0, tickets: [] }) }),
  )
  await page.getByRole('button', { name: /try again/i }).click()
  await expect(page.getByRole('heading', { name: /no tickets on this deployment/i })).toBeVisible({ timeout: 20000 })
})

test('a ticket page says it cannot reach the service, and says so differently for a missing thread', async ({ page }) => {
  await page.route('**/api/**', (route) => route.abort('failed'))
  await page.goto('/#/tickets/t-does-not-exist')
  await expect(page.getByRole('heading', { name: /can't reach/i })).toBeVisible()

  // A real 404 is a different sentence: the service answered, the thread is gone.
  await page.unroute('**/api/**')
  await page.route('**/api/tickets/t-does-not-exist', (route) =>
    route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: 'thread not found' }) }),
  )
  await page.getByRole('button', { name: /try again/i }).click()
  await expect(page.getByText(/not in the checkpointer/i)).toBeVisible({ timeout: 20000 })
  await expect(page.getByRole('heading', { name: /can't reach/i })).toHaveCount(0)
})

test('the system page states the four gaps in plain language', async ({ page }) => {
  await page.goto('/#/system')
  await expect(page.getByRole('heading', { name: /what this doesn't do yet/i })).toBeVisible()
  for (const phrase of [
    /decision record lives on the container's disk/i,
    /serialised by a lock inside one process/i,
    // The gap changed shape: the limiter exists now, and what remains true is
    // that it counts inside one process instead of at the edge.
    /counts inside one process, not at the edge/i,
    /429 and a Retry-After header/i,
    /no accounts, roles or per-operator identity/i,
  ]) {
    await expect(page.getByText(phrase)).toBeVisible()
  }
  // The stale claim this replaced: checkpoints are in Postgres and survive a
  // redeploy, so the page must not say state is a SQLite file on the disk.
  await expect(page.getByText(/State is a SQLite file/i)).toHaveCount(0)
})

test('the approval panel says the demo token is not access control', async ({ page, request }) => {
  const threadId = `t-e2e-perm-${Date.now().toString(36)}`
  const config = await (await request.get('/api/config')).json()
  let staged = false
  for (const order of ['ORD-1007', 'ORD-1009', 'ORD-1006', 'ORD-1001', 'ORD-1005', 'ORD-1011']) {
    const turn = await (
      await write(request, 'post', '/api/tickets', {
        data: { message: `I want a refund for ${order}, the item arrived damaged.`, thread_id: threadId },
        headers: { 'X-Demo-Token': config.demo_token },
      })
    ).json()
    if (turn.status === 'awaiting_approval') {
      staged = true
      break
    }
  }
  // Refunds are one per order and the API keeps that state, so a second project
  // in the same run can find the whole pool spent. Say so instead of failing.
  test.skip(!staged, 'every order in the refund pool has already been refunded on this API')

  await page.goto(`/#/tickets/${threadId}`)
  await expect(page.getByText(/not access control/i)).toBeVisible()
  await expect(page.getByText(/anyone with this link can approve/i)).toBeVisible()
  // and the operator identity is named, from the token rather than the form
  await expect(page.getByText(/comes from the token this deployment issued/i)).toBeVisible()
})

test('with accounts enabled, approving needs a signed-in operator', async ({ page, request }) => {
  const config = await (await request.get('/api/config')).json()
  test.skip(!config.accounts_enabled, 'this API has no accounts configured')

  const threadId = `t-e2e-auth-${Date.now().toString(36)}`
  let staged = false
  for (const order of ['ORD-1007', 'ORD-1009', 'ORD-1006', 'ORD-1001', 'ORD-1005', 'ORD-1011']) {
    const turn = await (
      await write(request, 'post', '/api/tickets', {
        data: { message: `I want a refund for ${order}, the item arrived damaged.`, thread_id: threadId },
        headers: { 'X-Demo-Token': config.demo_token },
      })
    ).json()
    if (turn.status === 'awaiting_approval') {
      staged = true
      break
    }
  }
  // Refunds are one per order and the API keeps that state, so a second project
  // in the same run can find the whole pool spent. Say so instead of failing.
  test.skip(!staged, 'every order in the refund pool has already been refunded on this API')

  await page.goto(`/#/tickets/${threadId}`)
  // The decision buttons are inert until an operator signs in.
  await expect(page.getByText(/approving needs a signed-in operator/i)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Approve and execute', exact: true })).toBeDisabled()

  await page.getByLabel('Operator email').fill(process.env.E2E_OPERATOR_EMAIL || 'priya@example.com')
  await page.getByLabel('Password').fill(process.env.E2E_OPERATOR_PASSWORD || 'correct horse battery staple')
  await page.getByRole('button', { name: /sign in/i }).click()

  await expect(page.getByText(/signed in as/i)).toBeVisible({ timeout: 20000 })
  await expect(page.getByRole('button', { name: 'Approve and execute', exact: true })).toBeEnabled()
})

test('a viewer session leaves the decision buttons inert and the thread parked', async ({ page, request }) => {
  const config = await (await request.get('/api/config')).json()
  test.skip(!config.accounts_enabled, 'this API has no accounts configured')

  const threadId = `t-e2e-viewer-${Date.now().toString(36)}`
  let staged = false
  for (const order of ['ORD-1007', 'ORD-1009', 'ORD-1006', 'ORD-1001', 'ORD-1005', 'ORD-1011']) {
    const turn = await (
      await write(request, 'post', '/api/tickets', {
        data: { message: `I want a refund for ${order}, the item arrived damaged.`, thread_id: threadId },
        headers: { 'X-Demo-Token': config.demo_token },
      })
    ).json()
    if (turn.status === 'awaiting_approval') {
      staged = true
      break
    }
  }
  // Refunds are one per order and the API keeps that state, so a second project
  // in the same run can find the whole pool spent. Say so instead of failing.
  test.skip(!staged, 'every order in the refund pool has already been refunded on this API')

  await page.goto(`/#/tickets/${threadId}`)
  await page.getByLabel('Operator email').fill(process.env.E2E_VIEWER_EMAIL || 'watch@example.com')
  await page.getByLabel('Password').fill(process.env.E2E_VIEWER_PASSWORD || 'correct horse battery staple')
  await page.getByRole('button', { name: /sign in/i }).click()

  await expect(page.getByText(/cannot decide it/i)).toBeVisible({ timeout: 20000 })
  await expect(page.getByRole('button', { name: 'Approve and execute', exact: true })).toBeDisabled()

  const state = await (await request.get(`/api/tickets/${threadId}`)).json()
  expect(state.status).toBe('awaiting_approval')
})
