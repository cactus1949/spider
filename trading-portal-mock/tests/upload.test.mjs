import test from 'node:test'
import assert from 'node:assert/strict'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { mkdtemp, rm, readdir } from 'node:fs/promises'
import { once } from 'node:events'
import { receiver } from '../fixtures/upload-receiver.mjs'

test('接收端单独运行，同一文件重传得到原回执，下载与输入逐字节一致', async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'upload-peer-'))
  const server = receiver(dir).listen(0, '127.0.0.1')
  await once(server, 'listening')
  t.after(async () => {
    await new Promise((r) => server.close(r))
    await rm(dir, { recursive: true, force: true })
  })
  const base = 'http://127.0.0.1:' + server.address().port
  async function send() {
    const f = new FormData()
    f.append('file', new Blob(['sample market workbook']), 'sample.xlsx')
    const res = await fetch(
      base + '/guangdong/data/upload?relativePath=/upload/publicData',
      { method: 'POST', body: f },
    )
    assert.equal(res.status, 200)
    return res.json()
  }
  const [a, b] = await Promise.all([send(), send()])
  assert.equal(a.receipt, b.receipt)
  assert.deepEqual(await readdir(dir), [a.receipt])
  assert.equal(
    await (await fetch(base + a.url)).text(),
    'sample market workbook',
  )
})
