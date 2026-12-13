// Screenshot + smoke script used during development.
// Seeds a few real tickets through the API, then captures every view at every
// viewport in the quality bar and reports layout faults it can detect.
//
//   node scripts/shots.mjs            # against http://127.0.0.1:4173
//   BASE=https://... node scripts/shots.mjs
import { chromium } from '@playwright/test'
import fs from 'node:fs'

const BASE = process.env.BASE || 'http://127.0.0.1:4173'
const OUT = process.env.OUT || '/tmp/shots'
const API = process.env.API || `${BASE}/api`

const VIEWPORTS = [
  { name: '320x568', width: 320, height: 568 },
  { name: '360x800', width: 360, height: 800 },
  { name: '375x812', width: 375, height: 812 },
  { name: '390x844', width: 390, height: 844 },
  { name: '430x932', width: 430, height: 932 },
  { name: '600x960', width: 600, height: 960 },
  { name: '768x1024', width: 768, height: 1024 },
  { name: '1024x768', width: 1024, height: 768 },
  { name: '1280x800', width: 1280, height: 800 },
  { name: '1366x768', width: 1366, height: 768 },
  { name: '1440x900', width: 1440, height: 900 },
  { name: '1920x1080', width: 1920, height: 1080 },
]

async function post(path, body) {
  const response = await fetch(API + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!response.ok) throw new Error(`${path} -> ${response.status} ${await response.text()}`)
  return response.json()
}

async function seed() {
  const stamp = Date.now().toString().slice(-6)
  const ids = {
    pending: `t-shot-${stamp}-a`,
    executed: `t-shot-${stamp}-b`,
    status: `t-shot-${stamp}-c`,
    escalated: `t-shot-${stamp}-d`,
    kb: `t-shot-${stamp}-e`,
  }

  await post('/tickets', {
    message: 'I want a refund for ORD-1007, the lamp arrived damaged.',
    thread_id: ids.pending,
  })

  await post('/tickets', {
    message: 'The blender in ORD-1009 arrived cracked, please refund it.',
    thread_id: ids.executed,
  })
  await post(`/tickets/${ids.executed}/approval`, {
    decision: 'approved',
    approver: 'Demo reviewer',
    note: 'photo evidence supplied',
  })

  await post('/tickets', { message: 'Where is my order ORD-1001?', thread_id: ids.status })

  await post('/tickets', {
    message: 'This is the third time this has gone wrong. I want to speak to a manager.',
    thread_id: ids.escalated,
  })

  await post('/tickets', {
    message: 'How long do refunds take to reach my card?',
    thread_id: ids.kb,
  })

  return ids
}

async function main() {
  fs.mkdirSync(OUT, { recursive: true })
  const ids = await seed()
  const browser = await chromium.launch()
  const report = []
  const problems = []

  for (const viewport of VIEWPORTS) {
    const context = await browser.newContext({
      viewport: { width: viewport.width, height: viewport.height },
      deviceScaleFactor: 1,
      reducedMotion: 'reduce',
    })
    const page = await context.newPage()
    const errors = []
    page.on('console', (message) => {
      if (message.type() === 'error') errors.push(message.text())
    })
    page.on('pageerror', (error) => errors.push(String(error)))

    const routes = [
      ['overview', '/#/overview'],
      ['queue', '/#/queue'],
      ['ticket-pending', `/#/tickets/${ids.pending}`],
      ['ticket-executed', `/#/tickets/${ids.executed}`],
      ['workflow', `/#/workflow`],
      ['system', '/#/system'],
    ]

    for (const [name, path] of routes) {
      await page.goto(BASE + path, { waitUntil: 'networkidle' })
      await page.waitForTimeout(450)
      const metrics = await page.evaluate(() => ({
        scrollWidth: document.documentElement.scrollWidth,
        innerWidth: window.innerWidth,
        bodyScroll: document.body.scrollWidth,
      }))
      if (metrics.scrollWidth > metrics.innerWidth + 1 || metrics.bodyScroll > metrics.innerWidth + 1) {
        problems.push(`${viewport.name} ${name}: horizontal overflow ${JSON.stringify(metrics)}`)
      }
      await page.screenshot({ path: `${OUT}/${viewport.name}-${name}.png`, fullPage: false })
    }

    report.push({ viewport: viewport.name, errors: [...new Set(errors)] })
    await context.close()
  }

  await browser.close()
  fs.writeFileSync(`${OUT}/report.json`, JSON.stringify({ ids, report, problems }, null, 2))
  console.log(JSON.stringify({ ids, problems, errors: report.filter((entry) => entry.errors.length) }, null, 2))
}

main().catch((error) => {
  console.error(error)
  process.exit(1)
})
