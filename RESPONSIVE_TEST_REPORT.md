# Responsive test report

Method: Playwright (Chromium) against the production build, measuring
`document.documentElement.scrollWidth - window.innerWidth` on each page at each
viewport, plus full-page screenshots for visual inspection.

Command:

```
cd frontend
BASE_URL=https://langgraph-support-agent.vercel.app npx playwright test --grep "viewport"
```

Result: PASS. 48 page/viewport combinations, zero horizontal overflow.

| Viewport | Class | Overview | Queue | Workflow | System |
| --- | --- | --- | --- | --- | --- |
| 320x568 | small mobile | 0 | 0 | 0 | 0 |
| 360x800 | mobile | 0 | 0 | 0 | 0 |
| 375x812 | mobile | 0 | 0 | 0 | 0 |
| 390x844 | mobile | 0 | 0 | 0 | 0 |
| 430x932 | large mobile | 0 | 0 | 0 | 0 |
| 600x960 | small tablet | 0 | 0 | 0 | 0 |
| 768x1024 | tablet | 0 | 0 | 0 | 0 |
| 1024x768 | large tablet | 0 | 0 | 0 | 0 |
| 1280x800 | laptop | 0 | 0 | 0 | 0 |
| 1366x768 | laptop | 0 | 0 | 0 | 0 |
| 1440x900 | desktop | 0 | 0 | 0 | 0 |
| 1920x1080 | desktop | 0 | 0 | 0 | 0 |

Values are overflow in CSS pixels; 0 means the document never exceeds the
viewport. Screenshots for the same matrix are produced by
`node scripts/shots.mjs` (six views per viewport, written to `/tmp/shots` by
default).

## What the layout does at each breakpoint

| Range | Shell | Navigation | Tables | Workflow |
| --- | --- | --- | --- | --- |
| < 520px | single column, topbar subtitle hidden | bottom bar, 5 items, 44px targets | card list | ordered step list |
| 520-860px | single column | bottom bar | card list | ordered step list |
| 861-1179px | 76px icon rail | rail | card list under 900px, table above | full canvas |
| 1180-1279px | 248px rail with labels | rail | table | full canvas |
| >= 1280px | 248px rail + sticky 396px inspector on a ticket | rail | table | full canvas |

## Faults found and fixed during this pass

- 320-390px: the "Needs your decision" row put the amount and the Review button
  beside the title, truncating the message to 20 characters. The row now stacks
  below 560px.
- Status badges were being squeezed by the flex row on the queue cards and broke
  mid-word ("Reso lved"). Badges no longer shrink.
- The workflow canvas was unusable in the 396px inspector column, where node
  cards overlapped. The inspector now uses the step list and the full canvas
  lives on the Workflow page.
- The 1366px KPI cards rendered value and footnote on one line; both are blocks.
- On a phone the topbar title and subtitle wrapped to three lines; the subtitle
  is hidden below 520px.

## Not verified

- Real iOS Safari and Android Chrome hardware. Chromium emulation only.
- Landscape phones (e.g. 844x390) are not in the required matrix and were not
  measured.
