import { chromium } from '@playwright/test'

const BASE = process.env.BASE || 'http://127.0.0.1:4174'
const THREAD = process.env.THREAD
const OUT = process.env.OUT || '/downloads'

const browser = await chromium.launch()

async function shot(name, width, height, path, act) {
  const context = await browser.newContext({ viewport: { width, height }, reducedMotion: 'reduce' })
  const page = await context.newPage()
  await page.goto(BASE + path, { waitUntil: 'networkidle' })
  await page.waitForTimeout(400)
  if (act) await act(page)
  await page.waitForTimeout(600)
  await page.screenshot({ path: `${OUT}/${name}.png`, fullPage: false })
  await context.close()
  console.log('shot', name)
}

const path = `/#/tickets/${THREAD}`

// Desktop: overdue banner + escalate button, before and after handing off.
await shot('lg-sla-1440-ticket', 1440, 900, path)
await shot('lg-sla-1440-escalated', 1440, 900, path, async (page) => {
  const button = page.getByRole('button', { name: /hand this to a person/i })
  if (await button.count()) {
    await button.first().click()
    await page.waitForTimeout(1200)
  } else {
    console.log('WARN: escalate button not found')
  }
})

// Mobile 390 and the narrowest supported 320.
await shot('lg-sla-390-escalated', 390, 844, path)
await shot('lg-sla-320-escalated', 320, 568, path)

// Queue overdue badge.
await shot('lg-sla-1440-queue', 1440, 900, '/#/queue')
await shot('lg-sla-390-queue', 390, 844, '/#/queue')

await browser.close()
