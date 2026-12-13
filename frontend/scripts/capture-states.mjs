// Captures the three connection states on a given build, by forcing each one.
import { chromium } from '@playwright/test'
const BASE = process.env.BASE
const TAG = process.env.TAG
const W = Number(process.env.W || 1440)
const H = Number(process.env.H || 900)
const b = await chromium.launch()

async function capture(mode) {
  const c = await b.newContext({ viewport: { width: W, height: H }, reducedMotion: 'reduce' })
  const p = await c.newPage()
  if (mode === 'down') await p.route('**/api/**', (r) => r.abort('failed'))
  if (mode === 'slow') await p.route('**/api/**', async (r) => { await new Promise((res) => setTimeout(res, 12000)); await r.continue() })
  if (mode === 'empty') await p.route('**/api/tickets**', (r) => r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ count: 0, tickets: [] }) }))
  await p.goto(`${BASE}/#/overview`, { waitUntil: 'load' })
  await p.waitForTimeout(mode === 'slow' ? 6000 : 2500)
  const text = await p.evaluate(() => document.body.innerText.replace(/\s+/g, ' ').slice(0, 220))
  await p.screenshot({ path: `/downloads/state-${mode}-${TAG}.png` })
  console.log(`${TAG} ${mode}: ${text}`)
  await c.close()
}
for (const mode of ['down', 'slow', 'empty']) await capture(mode)
await b.close()
