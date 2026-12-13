import { chromium } from '@playwright/test'

const BASE = 'https://langgraph-support-agent.vercel.app'
const browser = await chromium.launch()

const queue = await (await fetch('https://langgraph-support-agent.onrender.com/tickets?limit=5')).json()
let pending = queue.tickets.find((row) => row.status === 'awaiting_approval')
if (!pending) {
  const config = await (await fetch('https://langgraph-support-agent.onrender.com/config')).json()
  const created = await (
    await fetch('https://langgraph-support-agent.onrender.com/tickets', {
      method: 'POST',
      headers: { 'content-type': 'application/json', 'X-Demo-Token': config.demo_token },
      body: JSON.stringify({
        message: 'I want a refund for ORD-1006, the mug arrived broken.',
        thread_id: `t-shot-p0-${Date.now().toString(36)}`,
      }),
    })
  ).json()
  pending = { thread_id: created.thread_id }
}
const thread = pending?.thread_id
console.log('queue', queue.count, 'pending', thread)

async function shot(name, width, height, path, act) {
  const context = await browser.newContext({ viewport: { width, height }, reducedMotion: 'reduce' })
  const page = await context.newPage()
  await page.goto(BASE + path, { waitUntil: 'networkidle' })
  if (act) await act(page)
  await page.waitForTimeout(500)
  await page.screenshot({ path: `/downloads/${name}.png` })
  await context.close()
  console.log('shot', name)
}

await shot('lg-p0-1440-overview', 1440, 900, '/#/overview')
if (thread) await shot('lg-p0-1440-ticket', 1440, 900, `/#/tickets/${thread}`)
await shot('lg-p0-1440-system', 1440, 900, '/#/system')
await shot('lg-p0-390-overview', 390, 844, '/#/overview')
if (thread) await shot('lg-p0-390-ticket', 390, 844, `/#/tickets/${thread}`)

await browser.close()
