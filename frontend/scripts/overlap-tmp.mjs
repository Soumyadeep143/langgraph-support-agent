import { chromium } from '@playwright/test'
const BASE = process.env.BASE || 'https://langgraph-support-agent.vercel.app'
const ROUTES = (process.env.ROUTES || '/#/overview,/#/queue,/#/system').split(',')
const VPS = [[430, 932], [600, 960]]
const b = await chromium.launch()
for (const [w, h] of VPS) {
  for (const route of ROUTES) {
    const c = await b.newContext({ viewport: { width: w, height: h }, reducedMotion: 'reduce' })
    const p = await c.newPage()
    await p.goto(BASE + route, { waitUntil: 'load' })
    await p.waitForTimeout(1500)
    const hits = await p.evaluate(() => {
      const sel = (el) => {
        const cls = (el.className || '').toString().trim().split(/\s+/).slice(0, 2).join('.')
        const text = (el.textContent || '').trim().slice(0, 28)
        return `${el.tagName.toLowerCase()}${cls ? '.' + cls : ''}${text ? ` "${text}"` : ''}`
      }
      const nodes = [...document.querySelectorAll('button, a[href], input, [role="button"]')]
        .filter((el) => {
          const r = el.getBoundingClientRect()
          const cs = getComputedStyle(el)
          return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'
        })
      const out = []
      for (let i = 0; i < nodes.length; i += 1) {
        for (let j = i + 1; j < nodes.length; j += 1) {
          const a = nodes[i], bb = nodes[j]
          if (a.contains(bb) || bb.contains(a)) continue
          const ra = a.getBoundingClientRect(), rb = bb.getBoundingClientRect()
          const ox = Math.max(0, Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left))
          const oy = Math.max(0, Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top))
          if (ox <= 1 || oy <= 1) continue
          const inter = ox * oy
          const small = Math.min(ra.width * ra.height, rb.width * rb.height)
          const pct = Math.round((inter / small) * 100)
          if (pct < 5) continue
          out.push({ a: sel(a), b: sel(bb), pct, boxA: [Math.round(ra.x), Math.round(ra.y), Math.round(ra.width), Math.round(ra.height)], boxB: [Math.round(rb.x), Math.round(rb.y), Math.round(rb.width), Math.round(rb.height)] })
        }
      }
      return out.slice(0, 8)
    })
    console.log(`${w}x${h} ${route} overlaps=${hits.length}`)
    for (const hit of hits) console.log('   ', hit.pct + '%', hit.a, JSON.stringify(hit.boxA), 'OVER', hit.b, JSON.stringify(hit.boxB))
    await c.close()
  }
}
await b.close()
