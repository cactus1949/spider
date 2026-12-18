import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue2'
import { createRequire } from 'node:module'

const require = createRequire(import.meta.url)
export default defineConfig({
  plugins: [vue()],
  // Ant Design Vue 1.x calls moment.isMoment on the CommonJS export in dev.
  resolve: {alias: [{find: /^moment$/, replacement: require.resolve('moment/moment.js')}]},
  server: { host: '127.0.0.1' },
})
