<script setup>
import { NButton, NConfigProvider, NMessageProvider, NRadioButton, NRadioGroup, NSplit, darkTheme, dateEnUS, dateZhCN, enUS, zhCN } from 'naive-ui'
import { computed, onMounted, reactive, ref, watchEffect } from 'vue'
import FontPicker from './components/FontPicker.vue'
import ManualView from './components/ManualView.vue'
import RepoLink from './components/RepoLink.vue'
import TerminalWindow from './components/TerminalWindow.vue'
import { describeFont } from './engine/fontInfo.js'
import { useTerminal } from './engine/useTerminal.js'
import { Failure, LANGUAGES, choose, language, reason, t, text } from './i18n.js'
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
  if (!response.ok) throw new Failure('error.server', { status: response.status })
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
    if (mine === request) fail(text('error.download', { reason: reason(e) }))
  }
  window_.value?.focus()
}

async function openFile(file) {
  const mine = ++request
  try {
    const bytes = await file.arrayBuffer()
    if (mine === request) await start(system.value, bytes, file.name, true)
  } catch (e) {
    if (mine === request) fail(text('error.file', { name: file.name, reason: reason(e) }))
  }
}

function fail(error) {
  font.progress = null
  Object.assign(terminal.state, { loading: false, error })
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
  <n-config-provider :theme="theme === 'dark' ? darkTheme : null" :theme-overrides="theme === 'dark' ? dark : light" :locale="language === 'zh' ? zhCN : enUS" :date-locale="language === 'zh' ? dateZhCN : dateEnUS" class="fill">
    <n-message-provider>
      <div class="console" :class="{ wide }">
        <header>
          <div>
            <p class="eyebrow">{{ t('page.eyebrow') }}</p>
            <h1>{{ t('page.heading') }}</h1>
          </div>
          <p class="lead">{{ t('page.lead') }}</p>
          <div class="settings">
            <n-radio-group size="small" :value="language" :aria-label="t('language.label')" @update:value="choose">
              <n-radio-button v-for="l in LANGUAGES" :key="l.value" :value="l.value" :lang="l.tag">{{ l.label }}</n-radio-button>
            </n-radio-group>
            <n-button size="small" quaternary @click="theme = theme === 'dark' ? 'light' : 'dark'">{{ t(theme === 'dark' ? 'theme.light' : 'theme.dark') }}</n-button>
            <repo-link />
          </div>
        </header>
        <component :is="wide ? NSplit : 'div'" class="work" v-bind="wide ? { direction: 'horizontal', defaultSize: 0.56, min: 0.32, max: 0.74, resizeTriggerSize: 13 } : {}">
          <template v-if="wide" #1><terminal-window ref="window_" :terminal="terminal" :theme="theme" /></template>
          <template v-if="wide" #2>
            <div class="side">
              <font-picker :selected="current" :info="font.info" :file-name="font.name" :progress="font.progress" :local="font.local" @select="select" @open-file="openFile" />
              <manual-view class="manual" :source="system.manual[language]" :title="system.name" @run="run" />
            </div>
          </template>
          <template v-if="!wide" #default>
            <terminal-window ref="window_" class="tall" :terminal="terminal" :theme="theme" />
            <font-picker :selected="current" :info="font.info" :file-name="font.name" :progress="font.progress" :local="font.local" @select="select" @open-file="openFile" />
            <manual-view :source="system.manual[language]" :title="system.name" @run="run" />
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
.settings {
  display: flex;
  align-items: center;
  gap: 6px;
}
@media (max-width: 640px) {
  .settings {
    flex: 1 1 100%;
  }
  .settings .repo {
    margin-left: auto;
  }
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
