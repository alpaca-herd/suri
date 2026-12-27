// Test driver only. Renders one preset text per request in a real browser and reports its
// width. Page JS is disabled, the context is offline, and no output is ever fed back.
import { chromium, firefox } from 'playwright'
import { createInterface } from 'node:readline'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const name = process.argv[2]
const dir = resolve('.cache/limits')
mkdirSync(dir, { recursive: true })
const [type, options] = { chrome: [chromium, { channel: 'chrome' }], firefox: [firefox, {}] }[name]
const browser = await type.launch({ headless: true, ...options })
const say = data => process.stdout.write(JSON.stringify(data) + '\n')
say({ version: browser.version() })

async function render({ id, font, text, shot, timeout = 60000 }) {
  const face = readFileSync(join('fonts', font)).toString('base64')
  const path = join(dir, `${name}-${id}.html`)
  writeFileSync(path, `<!doctype html><meta charset="utf-8"><style>
@font-face{font-family:X;src:url(data:font/ttf;base64,${face})}
body{margin:0;background:#000}
b{display:inline-block;padding:20px 40px;font:400 32px X;letter-spacing:0;white-space:pre;
color:#8f8;background:#010;font-feature-settings:"calt" 1}</style><b>${text}</b>`)
  const context = await browser.newContext({ javaScriptEnabled: false, offline: true, deviceScaleFactor: 1 })
  try {
    const page = await context.newPage()
    page.setDefaultTimeout(timeout)
    const start = Date.now()
    await page.goto(pathToFileURL(path).href)
    const box = page.locator('b')
    // The load event already waits for data: fonts. Do not await promises here: with page JS
    // disabled, Firefox never settles them.
    const [width, fonts] = await box.evaluate(
      e => [e.getBoundingClientRect().width - 80, Array.from(document.fonts, f => f.status)])
    const seconds = (Date.now() - start) / 1000
    if (shot && width < 1000) await box.screenshot({ path: join(dir, shot) })
    return { id, width, fonts, seconds, characters: text.length }
  } finally {
    await context.close()
  }
}

process.on('SIGTERM', () => browser.close().finally(() => process.exit(1)))
const pending = new Set()
for await (const line of createInterface({ input: process.stdin })) {
  const request = JSON.parse(line)
  const job = render(request).catch(e => ({ id: request.id, error: String(e).slice(0, 300) }))
    .then(say).finally(() => pending.delete(job))
  pending.add(job)
}
await Promise.all(pending)
await browser.close()
