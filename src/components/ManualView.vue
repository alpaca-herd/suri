<script setup>
import MarkdownIt from 'markdown-it'
import anchor from 'markdown-it-anchor'
import { NAnchor, NAnchorLink } from 'naive-ui'
import { computed, nextTick, ref, watch } from 'vue'
import { language, t } from '../i18n.js'

const props = defineProps({ source: { type: String, required: true }, title: { type: String, required: true } })
const emit = defineEmits(['run'])
const body = ref(null)

// Headings get ids for the table of contents. A block marked ```run can be typed into the terminal.
const document_ = computed(() => {
  const toc = []
  const slug = (s) => `m-${s.trim().toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '-')}`
  const md = new MarkdownIt({ html: false, linkify: true }).use(anchor, {
    level: [2, 3],
    slugify: slug,
    tabIndex: false,
    callback: (token, { slug: id, title }) => {
      const item = { id, title, children: [] }
      if (token.tag === 'h2' || !toc.length) toc.push(item)
      else toc.at(-1).children.push(item)
    }
  })
  const fence = md.renderer.rules.fence
  md.renderer.rules.fence = (tokens, i, options, env, self) => {
    const { info, content } = tokens[i]
    if (info.trim() !== 'run') return fence(tokens, i, options, env, self)
    const code = md.utils.escapeHtml(content.replace(/\n$/, ''))
    return `<div class="example"><pre><code>${code}</code></pre><button type="button" data-run="${code}">${t('manual.run')}</button></div>\n`
  }
  const link = md.renderer.rules.link_open ?? ((tokens, i, options, _, self) => self.renderToken(tokens, i, options))
  md.renderer.rules.link_open = (tokens, i, ...rest) => {
    if (!tokens[i].attrGet('href').startsWith('#')) {
      tokens[i].attrSet('target', '_blank')
      tokens[i].attrSet('rel', 'noopener')
    }
    return link(tokens, i, ...rest)
  }
  return { html: md.render(props.source), toc }
})

function onClick(event) {
  const code = event.target.closest('[data-run]')?.dataset.run
  if (code) emit('run', code)
}
watch(
  () => props.source,
  () => nextTick(() => body.value?.scrollTo(0, 0))
)
</script>

<template>
  <section class="manual" :aria-label="t('manual.label', { name: title })">
    <header>
      <p class="eyebrow">{{ t('manual.eyebrow') }}</p>
      <h2>{{ title }}</h2>
    </header>
    <div class="columns">
      <nav :aria-label="t('manual.contents')">
        <p class="eyebrow">{{ t('manual.contents') }}</p>
        <n-anchor :key="title + language" :offset-target="() => body" :bound="40" :show-background="false" type="rail">
          <n-anchor-link v-for="h in document_.toc" :key="h.id" :title="h.title" :href="`#${h.id}`">
            <n-anchor-link v-for="c in h.children" :key="c.id" :title="c.title" :href="`#${c.id}`" />
          </n-anchor-link>
        </n-anchor>
      </nav>
      <!-- The text comes from this repository, and raw HTML in it is switched off. -->
      <article ref="body" tabindex="0" @click="onClick" v-html="document_.html" />
    </div>
  </section>
</template>

<style scoped>
.manual {
  container: manual / inline-size;
  display: flex;
  flex-direction: column;
  min-height: 0;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 4px;
}
header {
  padding: 10px 14px;
  background: var(--bg2);
  border-bottom: 1px solid var(--border);
  border-radius: 3px 3px 0 0;
}
h2 {
  margin: 0;
  font: 600 16px/1.35 var(--font-serif);
}
.columns {
  display: grid;
  grid-template-columns: 176px minmax(0, 1fr);
  flex: 1;
  min-height: 0;
}
nav {
  overflow-y: auto;
  padding: 14px 6px 14px 14px;
  border-right: 1px solid var(--border);
  scrollbar-width: thin;
}
nav .eyebrow {
  margin-bottom: 8px;
}
nav :deep(.n-anchor .n-anchor-link .n-anchor-link__title) {
  white-space: normal;
  overflow: visible;
}
article {
  overflow-y: auto;
  padding: 4px 20px 32px;
  scrollbar-width: thin;
  position: relative;
}
@container manual (max-width: 540px) {
  .columns {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto minmax(0, 1fr);
  }
  nav {
    max-height: 150px;
    border-right: 0;
    border-bottom: 1px solid var(--border);
  }
}

article :deep(h2) {
  margin: 28px 0 10px;
  padding-bottom: 5px;
  font: 600 19px/1.35 var(--font-serif);
  text-wrap: balance;
  border-bottom: 1px solid var(--border);
}
article :deep(h3) {
  margin: 22px 0 6px;
  font: 600 14px/1.5 var(--font-sans);
  color: var(--text);
}
article :deep(p),
article :deep(li) {
  max-width: 44em;
  color: var(--text2);
}
article :deep(p) {
  margin: 0 0 12px;
}
article :deep(ul),
article :deep(ol) {
  margin: 0 0 12px;
  padding-left: 1.4em;
}
article :deep(strong) {
  color: var(--text);
}
article :deep(a) {
  color: var(--accent2);
}
article :deep(code) {
  padding: 0.1em 0.35em;
  font: 0.88em/1.5 var(--font-mono);
  color: var(--text);
  background: var(--code-bg);
  border-radius: 2px;
  overflow-wrap: anywhere;
}
article :deep(pre) {
  margin: 0 0 12px;
  padding: 10px 12px;
  overflow-x: auto;
  background: var(--code-bg);
  border: 1px solid var(--border);
  border-radius: 4px;
}
article :deep(pre code) {
  padding: 0;
  font-size: 13px;
  background: none;
  overflow-wrap: normal;
}
article :deep(.example) {
  position: relative;
}
article :deep(.example pre) {
  padding-right: 64px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  border-left: 3px solid var(--accent);
}
article :deep(.example button) {
  position: absolute;
  top: 7px;
  right: 8px;
  padding: 2px 10px;
  font: 600 12px/1.7 var(--font-sans);
  color: var(--accent2);
  background: var(--surface);
  border: 1px solid var(--border2);
  border-radius: 3px;
  cursor: pointer;
}
article :deep(.example button:hover) {
  border-color: var(--accent);
}
article :deep(table) {
  display: block;
  width: max-content;
  max-width: 100%;
  margin: 0 0 14px;
  overflow-x: auto;
  border-collapse: collapse;
  font-size: 13px;
}
article :deep(th) {
  padding: 5px 12px 5px 0;
  text-align: left;
  white-space: nowrap;
  color: var(--text3);
  border-bottom: 1px solid var(--border2);
}
article :deep(td) {
  padding: 5px 12px 5px 0;
  vertical-align: top;
  color: var(--text2);
  border-bottom: 1px solid var(--border);
}
</style>
