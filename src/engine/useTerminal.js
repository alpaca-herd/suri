import { computed, onScopeDispose, reactive, shallowRef } from 'vue'
import { Failure, reason, text as message } from '../i18n.js'
import { PAD, STARTS, TAIL } from '../systems.js'

// Firefox splits a run after 32760 characters, so more padding is useless there. In Chrome a session
// that runs out of budget can be tried again with a longer line.
const CAN_GROW = !/firefox/i.test(navigator.userAgent)
const LONGEST = 520000
// After a deliberate end a missing cursor is no lack of budget.
const EXIT = /(^|[\n;\s])exit(\s+\d+)?\s*\n$/
// A kernel says itself that it has halted, whatever the reason.
const PANIC = /^Kernel panic/m

/**
 * One session of a guest system.
 *
 * The font has no memory between two shapings. A session is therefore the list of all keys typed
 * so far, and the font replays it from the start each time. `keys` holds "\n" for Enter.
 */
export function useTerminal() {
  const s = reactive({
    system: null,
    loading: false,
    error: null, // a text of i18n.js, like the next one
    notice: null, // a new object each time
    keys: '',
    columns: 80,
    busy: false,
    exhausted: false, // the budget did not suffice for `keys`, and `frame` is still the picture before
    over: false, // the guest has ended its session
    frame: null, // what the font drew last: { lines, cursor, state, milliseconds, keys, columns }
    padding: 0
  })
  const image = shallowRef(null)

  let worker = null
  let ticket = 0
  const waiting = new Map()
  let bytes = null
  let look = { dot: 2, ink: '#000', accent: '#c97b1a' }
  let stale = false
  let generation = 0
  let history = []
  let recalled = null // position in the history while the user browses it
  let draft = ''

  function boot() {
    worker?.terminate()
    for (const { reject } of waiting.values()) reject(new Error('cancelled'))
    waiting.clear()
    worker = new Worker(new URL('./worker.js', import.meta.url), { type: 'module' })
    worker.onmessage = ({ data }) => {
      const job = waiting.get(data.id)
      waiting.delete(data.id)
      if (!job) return
      if (data.error) job.reject(new Error(data.error))
      else job.resolve(data.frame)
    }
    worker.onerror = (e) => {
      s.error = e.message || message('error.worker')
    }
  }

  const ask = (order, transfer = []) =>
    new Promise((resolve, reject) => {
      const id = ++ticket
      waiting.set(id, { resolve, reject })
      worker.postMessage({ id, ...order }, transfer)
    })

  // The font of a session stays in memory, because a reset during a long shaping restarts the worker.
  const install = () => {
    const copy = bytes.slice(0)
    return ask({ kind: 'load', bytes: copy }, [copy])
  }

  /** Ends the old session. The next one can only start when its font is here, see open(). */
  function prepare(system) {
    generation++
    boot()
    Object.assign(s, { system, loading: true, busy: false, exhausted: false, over: false, error: null, keys: '', frame: null, padding: system.padding })
    history = []
    recalled = null
    image.value = null
  }

  async function open(system, fontBytes) {
    prepare(system)
    const mine = generation
    bytes = fontBytes
    try {
      await install()
      if (mine !== generation) return
      s.loading = false
      render()
    } catch (e) {
      if (mine !== generation) return
      s.loading = false
      s.error = message('error.refused', { reason: reason(e) })
    }
  }

  /** Never queues more than the newest state: whatever was typed meanwhile is shaped in one go. */
  async function render() {
    if (s.loading || s.error || !s.system) return
    if (s.busy) {
      stale = true
      return
    }
    s.busy = true
    const mine = generation
    try {
      do {
        stale = false
        const { keys, columns, padding, system } = s
        const text = STARTS[columns] + keys.replaceAll('\n', system.enter) + PAD.repeat(padding) + TAIL
        const frame = await ask({ kind: 'draw', text, columns, rows: system.rows, ...look })
        if (mine !== generation) return
        const over = frame.state === 'ended' && (EXIT.test(keys) || PANIC.test(frame.lines.join('\n')))
        if (frame.state === 'ended' && !over) {
          // Out of budget. The engine then also skips the last step, which moves the rows into place, so
          // this picture is of no use. Try a longer line where that helps, or keep the picture before.
          frame.image.close()
          if (!s.frame) throw new Failure('error.silent')
          if (CAN_GROW && padding < LONGEST) {
            s.padding = Math.min(LONGEST, padding * 4)
            stale = true
          } else s.exhausted = true
          continue
        }
        image.value?.close()
        image.value = frame.image
        const { image: _, ...rest } = frame
        s.frame = { ...rest, keys, columns }
        Object.assign(s, { exhausted: false, over })
      } while (stale)
    } catch (e) {
      if (mine === generation && e.message !== 'cancelled') s.error = reason(e)
    } finally {
      if (mine === generation) s.busy = false
    }
  }

  const lineStart = () => s.keys.lastIndexOf('\n') + 1
  const pending = () => s.keys.slice(lineStart())

  function change(keys) {
    s.keys = keys
    render()
  }

  /** Text from the keyboard or the clipboard. Line ends count as Enter. */
  function type(text) {
    if (s.over || !s.system) return
    let out = ''
    let dropped = false
    for (const c of text.replaceAll('\r\n', '\n').replaceAll('\t', ' ')) {
      if (c === '\n') out += c
      else if (c === s.system.enter || c < ' ' || c > '~') dropped = true
      else out += c
    }
    recalled = null
    const lines = (pending() + out).split('\n')
    history.push(...lines.slice(0, -1).filter((l) => l.trim() && l !== history.at(-1)))
    if (out) change(s.keys + out)
    if (dropped) s.notice = message(text.includes(s.system.enter) ? `notice.enter.${s.system.id}` : 'notice.ascii')
  }

  function erase(all = false) {
    if (s.over) return
    recalled = null
    const from = lineStart()
    if (s.keys.length > from) change(all ? s.keys.slice(0, from) : s.keys.slice(0, -1))
  }

  /** Up and down walk through the lines typed before, as in any shell. */
  function recall(step) {
    if (s.over || !history.length) return
    if (recalled === null) {
      if (step > 0) return
      draft = pending()
      recalled = history.length
    }
    recalled = Math.max(0, Math.min(history.length, recalled + step))
    change(s.keys.slice(0, lineStart()) + (history[recalled] ?? draft))
  }

  /** Starts over at once, also while the font is still busy with an old session. */
  function reset() {
    if (!s.system || !bytes) return
    if (s.busy) {
      const kept = history
      open(s.system, bytes).then(() => (history = kept))
      return
    }
    recalled = null
    Object.assign(s, { padding: s.system.padding, keys: '', exhausted: false, over: false })
    render()
  }

  function resize(columns) {
    if (columns === s.columns) return
    s.columns = columns
    render()
  }

  function restyle(next) {
    if (Object.keys(next).every((k) => look[k] === next[k])) return
    look = { ...look, ...next }
    render()
  }

  /** Keys that the picture does not show yet. */
  const ahead = computed(() => {
    const f = s.frame
    if (!f || f.columns !== s.columns || !s.keys.startsWith(f.keys)) return ''
    return s.keys.slice(f.keys.length)
  })

  onScopeDispose(() => worker?.terminate())
  return { state: s, image, ahead, prepare, open, type, erase, recall, reset, resize, restyle }
}
