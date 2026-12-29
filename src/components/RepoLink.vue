<script setup>
// A link to the repository with its number of stars. The icons are from GitHub's Octicons, see public/licenses/Octicons-MIT.txt.
import { computed, onMounted, ref } from 'vue'
import { REPOSITORY } from '../systems.js'
import { t, tag } from '../i18n.js'

// GitHub answers 60 questions per hour and address without a login, so the number is kept for an hour.
const KEY = 'suri-stars'
const HOUR = 3600e3
const stars = ref(null)
const short = computed(() => new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(stars.value).toLowerCase())
const label = computed(() => (stars.value === null ? t('repo.label') : t('repo.stars', { stars: stars.value.toLocaleString(tag.value) })))

function kept() {
  try {
    const { count, at } = JSON.parse(localStorage.getItem(KEY))
    return Number.isInteger(count) ? { count, at } : null
  } catch {
    return null
  }
}

onMounted(async () => {
  const old = kept()
  if (old) stars.value = old.count
  if (old && Math.abs(Date.now() - old.at) < HOUR) return
  try {
    const response = await fetch(`https://api.github.com/repos/${REPOSITORY}`, { signal: AbortSignal.timeout(10000) })
    const count = response.ok ? (await response.json()).stargazers_count : null
    if (!Number.isInteger(count)) return
    stars.value = count
    localStorage.setItem(KEY, JSON.stringify({ count, at: Date.now() }))
  } catch {
    // The link works without the number.
  }
})
</script>

<template>
  <a class="repo" :href="`https://github.com/${REPOSITORY}`" target="_blank" rel="noopener" :title="label" :aria-label="label">
    <svg class="mark" viewBox="0 0 16 16" aria-hidden="true"><path d="M6.766 11.328c-2.063-.25-3.516-1.734-3.516-3.656 0-.781.281-1.625.75-2.188-.203-.515-.172-1.609.063-2.062.625-.078 1.468.25 1.968.703.594-.187 1.219-.281 1.985-.281.765 0 1.39.094 1.953.265.484-.437 1.344-.765 1.969-.687.218.422.25 1.515.046 2.047.5.593.766 1.39.766 2.203 0 1.922-1.453 3.375-3.547 3.64.531.344.89 1.094.89 1.954v1.625c0 .468.391.734.86.547C13.781 14.359 16 11.53 16 8.03 16 3.61 12.406 0 7.984 0 3.563 0 0 3.61 0 8.031a7.88 7.88 0 0 0 5.172 7.422c.422.156.828-.125.828-.547v-1.25c-.219.094-.5.156-.75.156-1.031 0-1.64-.562-2.078-1.609-.172-.422-.36-.672-.719-.719-.187-.015-.25-.093-.25-.187 0-.188.313-.328.625-.328.453 0 .844.281 1.25.86.313.452.64.655 1.031.655s.641-.14 1-.5c.266-.265.47-.5.657-.656" /></svg>
    <span v-if="stars !== null" class="stars">
      <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 .25a.75.75 0 0 1 .673.418l1.882 3.815 4.21.612a.75.75 0 0 1 .416 1.279l-3.046 2.97.719 4.192a.751.751 0 0 1-1.088.791L8 12.347l-3.766 1.98a.75.75 0 0 1-1.088-.79l.72-4.194L.818 6.374a.75.75 0 0 1 .416-1.28l4.21-.611L7.327.668A.75.75 0 0 1 8 .25Z" /></svg>
      <span class="count">{{ short }}</span>
    </span>
  </a>
</template>

<style scoped>
.repo {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 28px;
  padding: 0 8px;
  border-radius: 3px;
  font: 500 13px/1 var(--font-mono);
  color: var(--text);
  text-decoration: none;
}
.repo:hover {
  background: var(--bg3);
}
svg {
  display: block;
  fill: currentColor;
}
.mark {
  width: 18px;
  height: 18px;
}
.stars {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.stars svg {
  width: 13px;
  height: 13px;
  color: var(--accent);
}
</style>
