import { chromium } from '@playwright/test'

const BASE = 'https://langgraph-support-agent.vercel.app'

// Grab the queue, then open a real ticket from it so the screenshots show real
// production state rather than a seeded local run.
const browser = await chromium.launch()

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

// Seed one pending refund so the ticket view has a real gate to show.
const seed = await fetch('https://langgraph-support-agent.onrender.com/tickets', {
  method: 'POST',
  headers: { 'content-type': 'application/json' },
  body: JSON.stringify({
    message: 'I want a refund for ORD-1005, the mug arrived chipped.',
    thread_id: `t-shot-prod-${Date.now().toString(36)}`,
  }),
})
const turn = await seed.json()
console.log('seeded', turn.thread_id, turn.status)

await shot('lg-1440-overview', 1440, 900, '/#/overview')
await shot('lg-1440-ticket', 1440, 900, `/#/tickets/${turn.thread_id}`)
await shot('lg-1440-workflow', 1440, 900, `/#/workflow`, async (page) => {
  await page.selectOption('select', turn.thread_id)
  await page.waitForTimeout(600)
})
await shot('lg-390-ticket', 390, 844, `/#/tickets/${turn.thread_id}`)
await shot('lg-390-overview', 390, 844, '/#/overview')
await shot('lg-768-queue', 768, 1024, '/#/queue')

await browser.close()
