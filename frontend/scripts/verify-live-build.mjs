// Compares the bundle the live console serves with the bundle this commit builds.
// node scripts/verify-live-build.mjs
import fs from 'node:fs'
const LIVE = process.env.LIVE || 'https://langgraph-support-agent.vercel.app/'
const local = fs.readFileSync(new URL('../dist/index.html', import.meta.url), 'utf8')
const localMatch = local.match(/assets\/(index-[A-Za-z0-9_-]+\.js)/)
const liveHtml = await (await fetch(LIVE, { cache: 'no-store' })).text()
const liveMatch = liveHtml.match(/assets\/(index-[A-Za-z0-9_-]+\.js)/)
const localBundle = localMatch ? localMatch[1] : '(none)'
const liveBundle = liveMatch ? liveMatch[1] : '(none)'
console.log(`local build: ${localBundle}`)
console.log(`live bundle: ${liveBundle}`)
console.log(localBundle === liveBundle ? 'MATCH: the live console is this build' : 'MISMATCH: the live console is a different build')
