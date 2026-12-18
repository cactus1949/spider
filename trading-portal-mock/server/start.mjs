import express from 'express'
import {
  existsSync,
  mkdirSync,
  readFileSync,
  renameSync,
  writeFileSync,
} from 'node:fs'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import { createPortal } from './app.mjs'

const root = fileURLToPath(new URL('../', import.meta.url))
const dir = path.join(root, '.local'),
  file = path.join(dir, 'config.json')
const app = createPortal({
  saved: existsSync(file) ? JSON.parse(readFileSync(file, 'utf8')) : {},
  save(value) {
    mkdirSync(dir, { recursive: true })
    writeFileSync(file + '.tmp', JSON.stringify(value, null, 2))
    renameSync(file + '.tmp', file)
  },
})
const dev = process.argv.includes('--dev')
if (dev) {
  const { createServer } = await import('vite')
  const vite = await createServer({ root, server: { middlewareMode: true } })
  app.use(vite.middlewares)
} else {
  const dist = path.join(root, 'dist')
  if (!existsSync(path.join(dist, 'index.html')))
    throw Error('请先执行 npm run build')
  app.use(express.static(dist))
}
const port = Number(process.env.PORT || 18765)
app.listen(port, '127.0.0.1', () =>
  console.log('本地模拟交易站 http://127.0.0.1:' + port),
)
