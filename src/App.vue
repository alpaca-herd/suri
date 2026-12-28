<script setup>
import { NButton, NConfigProvider, NMessageProvider, NSplit, darkTheme, dateZhCN, zhCN } from 'naive-ui'
import { computed, onMounted, reactive, ref, watchEffect } from 'vue'
import FontPicker from './components/FontPicker.vue'
import ManualView from './components/ManualView.vue'
import TerminalWindow from './components/TerminalWindow.vue'
import { describeFont } from './engine/fontInfo.js'
import { useTerminal } from './engine/useTerminal.js'
import { SYSTEMS, fontUrl } from './systems.js'
import { dark, light } from './theme.js'

// Light unless the visitor has chosen otherwise before.
const theme = ref(localStorage.getItem('suri-theme') === 'dark' ? 'dark' : 'light')
watchEffect(() => {
  document.documentElement.dataset.theme = theme.value
  localStorage.setItem('suri-theme', theme.value)
})

const wide = ref(true)
const media = window.matchMedia('(min-width: 960px)')
const follow = () => (wide.value = media.matches)
media.addEventListener('change', follow)
follow()

const terminal = useTerminal()
const window_ = ref(null)
const current = ref(SYSTEMS[0].id)
const system = computed(() => SYSTEMS.find((s) => s.id === current.value))
const font = reactive({ info: null, name: SYSTEMS[0].file, progress: null, local: false })
const cache = new Map()
let request = 0

async function download(url, onProgress) {
  const response = await fetch(url)
  if (!response.ok) throw new Error(`服务器返回 ${response.status}`)
  const total = Number(response.headers.get('content-length')) || 0
  const parts = []
  let got = 0
  for (const reader = response.body.getReader(); ; ) {
    const { done, value } = await reader.read()
    if (done) break
    parts.push(value)
    got += value.length
    // A compressed transfer counts fewer bytes than arrive here.
    if (total) onProgress(Math.min(99, Math.round((100 * got) / total)))
  }
  return new Blob(parts).arrayBuffer()
}

async function start(chosen, bytes, name, local) {
  font.info = await describeFont(bytes)
  Object.assign(font, { name, local, progress: null })
  await terminal.open(chosen, bytes)
}

async function select(id) {
  const mine = ++request
  current.value = id
  Object.assign(font, { info: null, name: system.value.file, progress: 0, local: false })
  terminal.prepare(system.value)
  try {
    if (!cache.has(id)) cache.set(id, await download(fontUrl(system.value), (p) => mine === request && (font.progress = p)))
    if (mine === request) await start(system.value, cache.get(id), system.value.file, false)
  } catch (e) {
    if (mine === request) fail(`字体载入失败：${e.message}`)
  }
  window_.value?.focus()
}

async function openFile(file) {
  const mine = ++request
  try {
    const bytes = await file.arrayBuffer()
    if (mine === request) await start(system.value, bytes, file.name, true)
  } catch (e) {
    if (mine === request) fail(`无法打开 ${file.name}：${e.message}`)
  }
}

function fail(text) {
  font.progress = null
  Object.assign(terminal.state, { loading: false, error: text })
}

function run(code) {
  terminal.erase(true)
  terminal.type(`${code}\n`)
  window_.value?.focus()
}

// No command is typed on its own: the session starts at an empty prompt.
onMounted(() => select(current.value))
</script>

<template>
  <n-config-provider :theme="theme === 'dark' ? darkTheme : null" :theme-overrides="theme === 'dark' ? dark : light" :locale="zhCN" :date-locale="dateZhCN" class="fill">
    <n-message-provider>
      <div class="console" :class="{ wide }">
        <header>
          <div>
            <p class="eyebrow">SURI 控制台</p>
            <h1>装在字体里的操作系统</h1>
          </div>
          <p class="lead">终端里的画面由浏览器自带的字体引擎算出，机器码、内存和屏幕都在选中的字体文件里。</p>
          <n-button size="small" quaternary @click="theme = theme === 'dark' ? 'light' : 'dark'">{{ theme === 'dark' ? '亮色' : '暗色' }}主题</n-button>
        </header>
        <component :is="wide ? NSplit : 'div'" class="work" v-bind="wide ? { direction: 'horizontal', defaultSize: 0.56, min: 0.32, max: 0.74, resizeTriggerSize: 13 } : {}">
          <template v-if="wide" #1><terminal-window ref="window_" :terminal="terminal" :theme="theme" /></template>
          <template v-if="wide" #2>
            <div class="side">
              <font-picker :selected="current" :info="font.info" :file-name="font.name" :progress="font.progress" :local="font.local" @select="select" @open-file="openFile" />
              <manual-view class="manual" :source="system.manual" :title="system.name" @run="run" />
            </div>
          </template>
          <template v-if="!wide" #default>
            <terminal-window ref="window_" class="tall" :terminal="terminal" :theme="theme" />
            <font-picker :selected="current" :info="font.info" :file-name="font.name" :progress="font.progress" :local="font.local" @select="select" @open-file="openFile" />
            <manual-view :source="system.manual" :title="system.name" @run="run" />
          </template>
        </component>
      </div>
    </n-message-provider>
  </n-config-provider>
</template>

<style scoped>
.fill {
  height: 100%;
}
.console {
  display: flex;
  flex-direction: column;
  min-height: 100%;
  padding: 0 18px 16px;
}
.console.wide {
  height: 100%;
}
header {
  display: flex;
  flex-wrap: wrap;
  align-items: end;
  gap: 4px 28px;
  padding: 14px 0 11px;
  margin-bottom: 14px;
  border-bottom: 2px solid var(--accent);
}
h1 {
  margin: 0;
  font: 600 22px/1.25 var(--font-serif);
}
.lead {
  flex: 1;
  min-width: 260px;
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--text2);
}
.work {
  flex: 1;
  min-height: 0;
}
.side {
  display: flex;
  flex-direction: column;
  gap: 14px;
  height: 100%;
  min-height: 0;
}
.manual {
  flex: 1;
}
.console:not(.wide) .work {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.tall {
  height: 70vh;
}
.work :deep(.n-split__resize-trigger) {
  background: transparent;
}
</style>
