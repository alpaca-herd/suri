<script setup>
import { NButton, NButtonGroup, NSpin, NTag, NTooltip, useMessage } from 'naive-ui'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { say, t } from '../i18n.js'
import { STARTS } from '../systems.js'

const props = defineProps({ terminal: { type: Object, required: true }, theme: { type: String, required: true } })
const { state, image, ahead } = props.terminal
const message = useMessage()

const view = ref(null)
const canvas = ref(null)
const input = ref(null)
const focused = ref(false)

// --- size: a dot of the font is a whole number of screen pixels, so that letters stay sharp
const ratio = ref(window.devicePixelRatio || 1)
const width = ref(0)
const zoom = ref(0) // steps away from the default size
const WIDTHS = Object.keys(STARTS).map(Number)

const dot = computed(() => {
  const best = Math.max(1, Math.round(2 * ratio.value))
  const fits = (d) => (33 * 6 * d) / ratio.value <= width.value
  let d = Math.max(1, Math.min(Math.ceil(4 * ratio.value), best + zoom.value))
  while (d > 1 && !fits(d)) d--
  return d
})
const cell = computed(() => (6 * dot.value) / ratio.value)
const line = computed(() => (10 * dot.value) / ratio.value)
const columns = computed(() => WIDTHS.filter((n) => (n + 1) * cell.value <= width.value).at(-1) ?? WIDTHS[0])

const observer = new ResizeObserver(([entry]) => {
  width.value = entry.contentRect.width
  ratio.value = window.devicePixelRatio || 1
})
onMounted(() => {
  observer.observe(view.value)
  width.value = view.value.clientWidth
  input.value.focus({ preventScroll: true })
})
onBeforeUnmount(() => observer.disconnect())

function paintStyle() {
  const css = getComputedStyle(document.documentElement)
  const color = (name) => css.getPropertyValue(name).trim()
  props.terminal.restyle({ dot: dot.value, ink: color('--text'), accent: color('--accent') })
}
watch([dot, () => props.theme], () => nextTick(paintStyle), { immediate: true })
watch(columns, (n) => props.terminal.resize(n), { immediate: true })

// --- picture
const used = computed(() => (state.frame?.lines.length ?? 0) + 1)
watch(
  image,
  async (bitmap) => {
    const c = canvas.value
    if (!c || !bitmap) return
    c.width = bitmap.width
    c.height = bitmap.height
    c.getContext('2d').drawImage(bitmap, 0, 0)
    await nextTick()
    view.value.scrollTop = view.value.scrollHeight
  },
  { flush: 'post' }
)
const pictureStyle = computed(() => ({
  width: `${(columns.value + 1) * cell.value}px`,
  height: `${Math.min(used.value, state.system?.rows ?? 1) * line.value}px`
}))
const canvasStyle = computed(() => {
  const f = state.frame
  return f && image.value ? { width: `${image.value.width / ratio.value}px`, height: `${image.value.height / ratio.value}px` } : {}
})
// Keys that are not in the picture yet, set in a font of the same width, right where they will appear.
const ghost = computed(() => {
  const c = state.frame?.cursor
  if (!ahead.value || !c) return null
  return {
    text: ahead.value.replaceAll('\n', '⏎\n'),
    style: {
      top: `${c.row * line.value}px`,
      width: `${columns.value * cell.value}px`,
      textIndent: `${c.col * cell.value}px`,
      fontSize: `${line.value}px`,
      lineHeight: `${line.value}px`
    }
  }
})

// --- status
const seconds = ref(0)
let clock = 0
watch(
  () => state.busy,
  (busy) => {
    clearInterval(clock)
    if (!busy) return
    const start = performance.now()
    seconds.value = 0
    clock = setInterval(() => (seconds.value = (performance.now() - start) / 1000), 100)
  }
)
onBeforeUnmount(() => clearInterval(clock))

watch(
  () => state.notice,
  (n) => n && message.warning(say(n), { duration: 5000 })
)
const status = computed(() => {
  if (state.error) return { type: 'error', text: t('status.error') }
  if (state.loading) return { type: 'default', text: t('status.loading') }
  if (state.busy) return { type: 'warning', text: seconds.value >= 0.3 ? t('status.busyFor', { n: seconds.value.toFixed(1) }) : t('status.busy') }
  if (state.exhausted) return { type: 'error', text: t('status.exhausted') }
  if (state.over) return { type: 'default', text: t('status.over') }
  if (state.frame?.state === 'waiting') return { type: 'success', text: t('status.waiting') }
  if (state.frame?.state === 'stopped') return { type: 'error', text: t('status.stopped') }
  return { type: 'default', text: t('status.preparing') }
})
const advice = computed(() => {
  if (state.error) return say(state.error)
  if (state.busy || !state.frame) return ''
  if (state.frame.state === 'stopped') return t('advice.stopped')
  if (state.exhausted) return t('advice.exhausted')
  if (state.over) return t('advice.over')
  if (state.frame.lines.length >= state.system.rows) return t('advice.full', { n: state.system.rows })
  return ''
})

// --- keyboard. The field always holds one blank, so that a phone's delete key has something to delete.
const BLANK = ' '
let composing = false
function onInput(event) {
  if (composing || event.isComposing) return
  const value = event.target.value
  if (value.length < BLANK.length) props.terminal.erase()
  else if (value !== BLANK) props.terminal.type(value.startsWith(BLANK) ? value.slice(1) : value)
  event.target.value = BLANK
}
function onKeydown(event) {
  if (composing || event.isComposing) return
  const t = props.terminal
  const letter = event.ctrlKey && !event.altKey && !event.metaKey ? event.key.toLowerCase() : ''
  const actions = {
    Enter: () => t.type('\n'),
    Backspace: () => t.erase(event.ctrlKey || event.metaKey),
    ArrowUp: () => t.recall(-1),
    ArrowDown: () => t.recall(1)
  }
  if (actions[event.key]) actions[event.key]()
  else if (letter === 'u') t.erase(true)
  else if (letter === 'l') t.reset()
  else return
  event.preventDefault()
}

async function copyScreen() {
  const text = state.frame?.lines.join('\n') ?? ''
  try {
    await navigator.clipboard.writeText(text)
    message.success(t('terminal.copied'))
  } catch {
    message.error(t('terminal.copyFailed'))
  }
}
function restart() {
  props.terminal.reset()
  input.value.focus()
}
defineExpose({ focus: () => input.value?.focus() })
</script>

<template>
  <section class="terminal" :class="{ focused }" :aria-label="t('terminal.eyebrow')">
    <header>
      <div class="title">
        <p class="eyebrow">{{ t('terminal.eyebrow') }}</p>
        <h2>{{ state.system ? t(`system.${state.system.id}.program`) : '—' }}</h2>
      </div>
      <n-tag :type="status.type" size="small" :bordered="false" class="status" aria-live="polite">{{ status.text }}</n-tag>
      <div class="tools">
        <n-button-group size="small">
          <n-button :disabled="dot <= 1" :aria-label="t('terminal.smaller')" @click="zoom--">A−</n-button>
          <n-button :disabled="(33 * 6 * (dot + 1)) / ratio > width || dot >= Math.ceil(4 * ratio)" :aria-label="t('terminal.larger')" @click="zoom++">A+</n-button>
        </n-button-group>
        <n-button size="small" :disabled="!state.frame" @click="copyScreen">{{ t('terminal.copy') }}</n-button>
        <n-tooltip>
          <template #trigger><n-button size="small" type="primary" ghost :disabled="!state.system || state.loading" @click="restart">{{ t('terminal.reset') }}</n-button></template>
          {{ t('terminal.resetHint') }}
        </n-tooltip>
      </div>
    </header>

    <div class="screen" @click="input.focus({ preventScroll: true })">
      <div ref="view" class="view">
        <div class="picture" :style="pictureStyle">
          <canvas ref="canvas" :style="canvasStyle" aria-hidden="true" />
          <span v-if="ghost" class="ghost" :style="ghost.style" aria-hidden="true">{{ ghost.text }}</span>
        </div>
        <n-spin v-if="state.loading" class="spin" size="small" :description="t('terminal.loading')" />
      </div>
      <textarea
        ref="input"
        class="input"
        :aria-label="t('terminal.input')"
        autocapitalize="off"
        autocomplete="off"
        autocorrect="off"
        spellcheck="false"
        :value="BLANK"
        @input="onInput"
        @keydown="onKeydown"
        @compositionstart="composing = true"
        @compositionend="(composing = false), onInput($event)"
        @focus="focused = true"
        @blur="focused = false"
      />
      <pre class="sr-only" aria-live="polite">{{ state.frame?.lines.join('\n') }}</pre>
    </div>

    <p v-if="advice" class="advice" role="status">{{ advice }}</p>
    <footer>
      <span>{{ t('terminal.columns', { n: columns }) }}</span>
      <span v-if="state.frame">{{ t('terminal.shaped', { n: (state.frame.milliseconds / 1000).toFixed(2) }) }}</span>
      <span>{{ t('terminal.typed', { n: state.keys.length }) }}</span>
      <span class="keys">{{ t('terminal.keys') }}</span>
    </footer>
  </section>
</template>

<style scoped>
.terminal {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 4px;
}
.terminal.focused {
  border-color: var(--accent);
}
header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  padding: 10px 14px;
  background: var(--bg2);
  border-bottom: 1px solid var(--border);
  border-radius: 3px 3px 0 0;
}
.title {
  min-width: 0;
}
h2 {
  margin: 0;
  font: 600 16px/1.35 var(--font-serif);
}
.status {
  font-variant-numeric: tabular-nums;
}
.tools {
  display: flex;
  gap: 8px;
  margin-left: auto;
}
.screen {
  position: relative;
  flex: 1;
  min-height: 0;
  padding: 14px 0 14px 16px;
  cursor: text;
}
.view {
  position: relative;
  height: 100%;
  overflow: hidden auto;
  scrollbar-width: thin;
}
.picture {
  position: relative;
  overflow: hidden;
}
canvas {
  display: block;
}
.ghost {
  position: absolute;
  left: 0;
  font-family: var(--font-mono);
  color: var(--text3);
  white-space: pre-wrap;
  word-break: break-all;
}
.spin {
  position: absolute;
  inset: 0;
}
.input {
  position: absolute;
  left: 0;
  bottom: 0;
  width: 1px;
  height: 1em;
  padding: 0;
  border: 0;
  opacity: 0;
  resize: none;
  font-size: 16px;
}
.advice {
  margin: 0;
  padding: 9px 14px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--text2);
  background: var(--bg3);
  border-left: 3px solid var(--accent);
}
footer {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 18px;
  padding: 7px 14px;
  font: 12px/1.6 var(--font-mono);
  color: var(--text3);
  border-top: 1px solid var(--border);
}
.keys {
  margin-left: auto;
}
@media (max-width: 600px) {
  .tools {
    width: 100%;
    margin-left: 0;
  }
  .keys {
    display: none;
  }
}
</style>
