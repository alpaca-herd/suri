<script setup>
import { NButton, NProgress, NTooltip, NUpload } from 'naive-ui'
import { megabytes } from '../engine/fontInfo.js'
import { SYSTEMS, licenseUrl } from '../systems.js'

defineProps({
  selected: { type: String, required: true },
  info: { type: Object, default: null }, // what describeFont found in the loaded file
  fileName: { type: String, required: true },
  progress: { type: Number, default: null }, // 0 to 100 while a font is on its way
  local: { type: Boolean, default: false }
})
const emit = defineEmits(['select', 'open-file'])

function takeFile({ file }) {
  emit('open-file', file.file)
  return false // read here, never uploaded
}
</script>

<template>
  <section class="fonts" aria-labelledby="fonts-title">
    <header>
      <div>
        <p class="eyebrow">字体文件</p>
        <h2 id="fonts-title">选择要启动的系统</h2>
      </div>
      <n-tooltip>
        <template #trigger>
          <n-upload :show-file-list="false" accept=".ttf,.otf" :on-before-upload="takeFile" class="upload">
            <n-button size="small">打开本地字体…</n-button>
          </n-upload>
        </template>
        用你自己构建的字体代替当前系统的字体。文件只在本机读取。
      </n-tooltip>
    </header>

    <div class="choices" role="radiogroup" aria-labelledby="fonts-title">
      <label v-for="s in SYSTEMS" :key="s.id" class="choice" :class="{ on: s.id === selected }">
        <input type="radio" name="system" :value="s.id" :checked="s.id === selected" @change="emit('select', s.id)" />
        <span class="name">{{ s.name }}</span>
        <code>{{ s.id === selected && local ? fileName : s.file }}</code>
        <span class="summary">{{ s.summary }}</span>
      </label>
    </div>

    <n-progress v-if="progress !== null" type="line" :percentage="progress" :height="3" :show-indicator="false" class="progress" aria-label="字体下载进度" />
    <dl v-else-if="info" class="facts">
      <div>
        <dt>大小</dt>
        <dd>{{ megabytes(info.size) }}</dd>
      </div>
      <div>
        <dt>字形</dt>
        <dd>{{ info.glyphs.toLocaleString('zh-CN') }}</dd>
      </div>
      <div>
        <dt>查找表</dt>
        <dd>{{ info.lookups.toLocaleString('zh-CN') }}</dd>
      </div>
      <div v-if="info.sha256" class="hash">
        <dt>SHA-256</dt>
        <dd :title="info.sha256">{{ info.sha256.slice(0, 16) }}…</dd>
      </div>
      <div v-for="s in local ? [] : SYSTEMS.filter((s) => s.id === selected)" :key="s.id">
        <dt>许可证</dt>
        <dd><a :href="licenseUrl(s)" target="_blank" rel="noopener">{{ s.license.name }}</a></dd>
      </div>
    </dl>
  </section>
</template>

<style scoped>
.fonts {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 4px;
}
header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  background: var(--bg2);
  border-bottom: 1px solid var(--border);
  border-radius: 3px 3px 0 0;
}
h2 {
  margin: 0;
  font: 600 16px/1.35 var(--font-serif);
}
.upload {
  width: auto;
}
.choices {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
}
.choice {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 2px 10px;
  align-content: start;
  padding: 11px 14px 12px 12px;
  border-left: 3px solid transparent;
  cursor: pointer;
}
.choice:hover {
  background: var(--bg);
}
.choice.on {
  background: var(--bg);
  border-left-color: var(--accent);
}
.choice:has(:focus-visible) {
  outline: 2px solid var(--accent);
  outline-offset: -2px;
}
.choice input {
  position: absolute;
  opacity: 0;
  pointer-events: none;
}
.name {
  font-weight: 600;
}
.choice code {
  align-self: center;
  max-width: 130px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font: 12px/1.5 var(--font-mono);
  color: var(--accent2);
}
.summary {
  grid-column: 1 / -1;
  font-size: 13px;
  line-height: 1.55;
  color: var(--text2);
}
.progress {
  display: block;
  padding: 0;
}
.facts {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 20px;
  margin: 0;
  padding: 8px 14px;
  font: 12px/1.6 var(--font-mono);
  border-top: 1px solid var(--border);
}
.facts div {
  display: flex;
  gap: 6px;
}
dt {
  color: var(--text3);
}
dd {
  margin: 0;
  color: var(--text2);
}
dd a {
  color: var(--accent2);
}
</style>
