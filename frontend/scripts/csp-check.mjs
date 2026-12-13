// Loads the built app with the CSP from vercel.json applied and reports violations.
import { chromium } from '@playwright/test'
const BASE = 'http://127.0.0.1:4180'
const b = await chromium.launch()
let violations = 0
for (const route of ['/#/overview', '/#/queue', '/#/system']) {
  const c = await b.newContext({ viewport: { width: 1440, height: 900 } })
  const p = await c.newPage()
  const msgs = []
  p.on('console', (m) => { if (m.type() === 'error') msgs.push(m.text()) })
  p.on('pageerror', (e) => msgs.push('pageerror: ' + e.message))
  await p.goto(BASE + route, { waitUntil: 'networkidle' })
  await p.waitForTimeout(800)
  const rendered = await p.evaluate(() => document.querySelectorAll('h1, h2').length > 0)
  const csp = msgs.filter((m) => /Content Security Policy|Refused to/i.test(m))
  violations += csp.length
  console.log(`${route} rendered=${rendered} cspViolations=${csp.length} ${csp.slice(0, 2).join(' | ')}`)
  await c.close()
}
console.log(violations === 0 ? 'CSP CLEAN' : `${violations} violations`)
await b.close()
