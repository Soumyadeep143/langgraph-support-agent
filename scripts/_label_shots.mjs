import { chromium } from '@playwright/test'

const BASE = 'http://127.0.0.1:4173'
const API = 'http://127.0.0.1:8000'
const config = await (await fetch(`${API}/config`)).json()
const created = await (
  await fetch(`${API}/tickets`, {
    method: 'POST',
    headers: { 'content-type': 'application/json', 'X-Demo-Token': config.demo_token },
    body: JSON.stringify({
      message: 'I want a refund for ORD-1007, the lamp arrived damaged.',
      thread_id: `t-local-label-${Date.now().toString(36)}`,
    }),
  })
).json()
console.log('seeded', created.thread_id, created.status, 'simulated:', created.pending_action?.simulated)

const browser = await chromium.launch()
for (const [name, width, height, path] of [
  ['lg-label-1440-gate', 1440, 900, `/#/tickets/${created.thread_id}`],
  ['lg-label-1440-system-tools', 1440, 900, '/#/system'],
  ['lg-label-390-gate', 390, 844, `/#/tickets/${created.thread_id}`],
]) {
  const context = await browser.newContext({ viewport: { width, height }, reducedMotion: 'reduce' })
  const page = await context.newPage()
  await page.goto(BASE + path, { waitUntil: 'networkidle' })
  if (name.includes('system')) {
    await page.evaluate(() => window.scrollTo(0, 900))
  }
  await page.waitForTimeout(400)
  await page.screenshot({ path: `/downloads/${name}.png` })
  await context.close()
  console.log('shot', name)
}
await browser.close()
