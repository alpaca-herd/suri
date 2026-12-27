// Test driver only. Opens a terminal page in a real browser with page scripting disabled and
// the network off, types into the editable line with real key events, and takes screenshots.
// Usage: node tests/terminal.mjs <chrome|firefox> <page.html>, one JSON request per line:
//   {"id":0,"keys":null} shows the page as shipped, {"id":1,"keys":"DIR!"} retypes the line.
import { chromium, firefox } from 'playwright'
import { createInterface } from 'node:readline'
import { mkdirSync } from 'node:fs'
import { basename, join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const [name, file] = process.argv.slice(2)
const dir = resolve('.cache/terminal')
mkdirSync(dir, { recursive: true })
const [type, options] = { chrome: [chromium, { channel: 'chrome' }], firefox: [firefox, {}] }[name]
const browser = await type.launch({ headless: true, ...options })
process.on('SIGTERM', () => browser.close().finally(() => process.exit(1)))
const say = data => process.stdout.write(JSON.stringify(data) + '\n')
say({ version: browser.version() })
const context = await browser.newContext({ javaScriptEnabled: false, offline: true, deviceScaleFactor: 1,
  viewport: { width: 1000, height: 1100 } })
const requests = []
context.on('request', r => { if (!/^(file|data):/.test(r.url())) requests.push(r.url()) })
const page = await context.newPage()
page.setDefaultTimeout(60000)
let start = Date.now()
await page.goto(pathToFileURL(resolve(file)).href)
const line = page.locator('#line')
for await (const text of createInterface({ input: process.stdin })) {
  const { id, keys } = JSON.parse(text)
  if (keys !== null) {
    await line.click()
    await page.keyboard.press('Control+A')
    start = Date.now()
    if (keys) await page.keyboard.type(keys)   // one key event per character, each reshapes the line
    else await page.keyboard.press('Delete')
  }
  const shot = join(dir, `${name}-${basename(file, '.html')}-${id}.png`)
  await line.screenshot({ path: shot })
  const [size, fonts, typed] = await line.evaluate(e => [parseFloat(getComputedStyle(e).fontSize),
    Array.from(document.fonts, f => f.status), e.textContent])
  say({ id, shot, size, fonts, typed, requests, seconds: (Date.now() - start) / 1000 })
}
await browser.close()
