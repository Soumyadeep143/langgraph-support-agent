// Cumulative Layout Shift measured in the real page, not estimated.
import { chromium } from '@playwright/test'
const BASE = process.env.BASE || 'http://127.0.0.1:4175'
const THREAD = process.env.THREAD || ''
const ROUTES = ['/#/overview', '/#/queue', THREAD ? `/#/tickets/${THREAD}` : null, '/#/system'].filter(Boolean)
const b = await chromium.launch()
for (const [w, h] of [[1440, 900], [390, 844]]) {
  for (const route of ROUTES) {
    const c = await b.newContext({ viewport: { width: w, height: h } })
    const p = await c.newPage()
    await p.addInitScript(() => {
      window.__cls = 0
      window.__shifts = []
      new PerformanceObserver((list) => {
        for (const e of list.getEntries()) {
          if (!e.hadRecentInput) {
            window.__cls += e.value
            window.__shifts.push({ v: +e.value.toFixed(4), t: Math.round(e.startTime) })
          }
        }
      }).observe({ type: 'layout-shift', buffered: true })
    })
    await p.goto(BASE + route, { waitUntil: 'load' })
    await p.waitForTimeout(4000)
    const r = await p.evaluate(() => ({ cls: +window.__cls.toFixed(4), shifts: window.__shifts.slice(0, 6) }))
    console.log(`${w}x${h} ${route} CLS=${r.cls} ${JSON.stringify(r.shifts)}`)
    await c.close()
  }
}
await b.close()
