import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

export default defineConfig({
  // Relative paths, so that the build runs from any folder of any static server.
  base: './',
  plugins: [vue()],
  worker: { format: 'es' },
  // The notices of all bundled packages. The fonts and the systems have theirs in public/licenses/.
  build: { license: { fileName: 'licenses/packages.md' } }
})
