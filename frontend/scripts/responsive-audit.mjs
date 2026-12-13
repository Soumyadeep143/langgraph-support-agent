// Measured responsive audit: horizontal overflow, clipped text, small touch targets.
// node scripts/responsive-audit.mjs   (BASE=http://127.0.0.1:4176 THREAD=t-...)
import { chromium } from '@playwright/test'
const BASE = process.env.BASE || 'http://127.0.0.1:4176'
const THREAD = process.env.THREAD || ''
const VIEWPORTS = [
  [320, 568], [360, 800], [375, 812], [390, 844], [430, 932], [600, 960],
  [768, 1024], [1024, 768], [1280, 800], [1366, 768], [1440, 900], [1920, 1080],
]
const ROUTES = (
  process.env.ROUTES
    ? process.env.ROUTES.split(',')
    : ['/#/overview', '/#/queue', THREAD ? `/#/tickets/${THREAD}` : null, '/#/system']
).filter(Boolean)
const b = await chromium.launch()
let faults = 0
for (const [w, h] of VIEWPORTS) {
  for (const route of ROUTES) {
    const c = await b.newContext({ viewport: { width: w, height: h }, reducedMotion: 'reduce' })
    const p = await c.newPage()
    // A live deployment polls, so networkidle can wait far too long there.
    // WAIT=load trades that for a fixed settle window.
    await p.goto(BASE + route, { waitUntil: process.env.WAIT === 'load' ? 'load' : 'networkidle' })
    await p.waitForTimeout(process.env.WAIT === 'load' ? 1200 : 300)
    const r = await p.evaluate(() => {
      const doc = document.documentElement
      const overflowX = doc.scrollWidth - doc.clientWidth
      const wide = []
      for (const el of document.querySelectorAll('body *')) {
        const rect = el.getBoundingClientRect()
        if (rect.width === 0 || rect.height === 0) continue
        if (rect.right > window.innerWidth + 1 || rect.left < -1) {
          const cs = getComputedStyle(el)
          if (cs.position === 'fixed' || cs.overflow === 'hidden') continue
          // A horizontally scrollable strip (the queue filter tabs) is reachable
          // by scrolling, so it is not an overflow fault.
          let scrollable = false
          for (let up = el.parentElement; up; up = up.parentElement) {
            const ox = getComputedStyle(up).overflowX
            if (ox === 'auto' || ox === 'scroll') { scrollable = true; break }
          }
          if (scrollable) continue
          wide.push(`${el.tagName.toLowerCase()}.${(el.className || '').toString().split(' ')[0]} right=${Math.round(rect.right)}`)
        }
      }
      const small = []
      for (const el of document.querySelectorAll('button, a[href], input, select, [role="button"]')) {
        const rect = el.getBoundingClientRect()
        if (rect.width === 0 || rect.height === 0) continue
        const cs = getComputedStyle(el)
        if (cs.visibility === 'hidden') continue
        if (rect.height < 24 || rect.width < 24) {
          small.push(`${el.tagName.toLowerCase()} "${(el.textContent || el.getAttribute('aria-label') || '').trim().slice(0, 22)}" ${Math.round(rect.width)}x${Math.round(rect.height)}`)
        }
      }
      return { overflowX, wide: wide.slice(0, 4), small: small.slice(0, 6) }
    })
    const bad = r.overflowX > 0 || r.wide.length || r.small.length
    if (bad) {
      faults += 1
      console.log(`${w}x${h} ${route} overflowX=${r.overflowX} wide=${JSON.stringify(r.wide)} small=${JSON.stringify(r.small)}`)
    }
    await c.close()
  }
}
console.log(faults === 0 ? 'NO FAULTS across 12 viewports x ' + ROUTES.length + ' routes' : `${faults} viewport/route combinations with faults`)
await b.close()
