// Draws one line of text with the guest font, and nothing else. The browser's own text engine runs the
// machine while it shapes that line. This file only supplies the text and reads the finished picture.
// It lives in a worker because shaping takes up to several seconds and would block the page.
import { LETTERS } from './letters.js'

// All fonts share one grid: a letter has 5 x 7 dots, a cell 6 x 10, and ten dots make one em.
const DOTS = { em: 10, cell: 6, wide: 5, high: 7, baseline: 8 }

let family = ''
let face = null
let serial = 0

async function load(bytes) {
  const name = `Guest${++serial}`
  const next = new FontFace(name, bytes)
  await next.load()
  if (face) self.fonts.delete(face)
  self.fonts.add(next)
  face = next
  family = name
}

function draw({ text, columns, rows, dot, ink, accent }) {
  // One cell more than the screen has columns: the cursor may stand behind the last one.
  const cell = DOTS.cell * dot
  const line = DOTS.em * dot
  const canvas = new OffscreenCanvas((columns + 1) * cell, rows * line)
  const g = canvas.getContext('2d', { willReadFrequently: true })
  g.font = `${line}px ${family}`
  g.textBaseline = 'alphabetic'
  // Chrome shapes a canvas text word by word, unless ligatures are on and involve the space.
  // The whole machine must be one run.
  g.textRendering = 'optimizeLegibility'
  g.fillStyle = ink
  const start = performance.now()
  // Letters begin half a dot inside their cell. The shift puts them on whole pixels.
  g.fillText(text, -dot / 2, DOTS.baseline * dot)
  const { data, width } = g.getImageData(0, 0, canvas.width, canvas.height)
  const milliseconds = performance.now() - start

  const lit = (x, y) => data[(y * width + x) * 4 + 3] > 127
  const half = dot >> 1
  const read = (row, col) => {
    let code = ''
    for (let c = 0; c < DOTS.wide; c++) {
      let bits = 0
      for (let b = 0; b < DOTS.high; b++) {
        const x = col * cell + c * dot + half
        const y = row * line + (DOTS.baseline - 1 - b) * dot + half
        if (lit(x, y)) bits |= 1 << b
      }
      code += bits.toString(16).padStart(2, '0')
    }
    return LETTERS[code] ?? '\ufffd'
  }
  const lines = []
  for (let row = 0; row < rows; row++) {
    let s = ''
    for (let col = 0; col <= columns; col++) s += read(row, col)
    lines.push(s.trimEnd())
  }
  while (lines.length && !lines.at(-1)) lines.pop()

  // The font ends the screen with a mark of its own: _ waits for a key, ? met something the font lacks.
  // Without one the machine has halted, or the work budget of this shaping ran out.
  const last = lines.at(-1) ?? ''
  const state = { _: 'waiting', '?': 'stopped' }[last.at(-1)] ?? 'ended'
  let cursor = null
  if (state !== 'ended') {
    cursor = { row: lines.length - 1, col: last.length - 1 }
    lines[lines.length - 1] = last.slice(0, -1)
    g.globalCompositeOperation = 'source-atop'
    g.fillStyle = accent
    g.fillRect(cursor.col * cell, cursor.row * line, cell, line)
  }
  return { image: canvas.transferToImageBitmap(), lines, cursor, state, milliseconds }
}

self.onmessage = async ({ data }) => {
  try {
    if (data.kind === 'load') {
      await load(data.bytes)
      self.postMessage({ id: data.id })
    } else {
      const frame = draw(data)
      self.postMessage({ id: data.id, frame }, [frame.image])
    }
  } catch (error) {
    self.postMessage({ id: data.id, error: error?.message || String(error) })
  }
}
