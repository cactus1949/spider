// Optional upload peer. This process is independent of the simulated market.
import http from 'node:http'
import { createHash, randomUUID } from 'node:crypto'
import { mkdir, readFile, writeFile, rename, rm } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

export function receiver(dir) {
  const json = (res, status, body) =>
    res
      .writeHead(status, { 'Content-Type': 'application/json' })
      .end(JSON.stringify(body))
  return http.createServer(async (req, res) => {
    try {
      const url = new URL(req.url, 'http://localhost')
      if (req.method === 'POST' && url.pathname === '/guangdong/data/upload') {
        const buffers = []
        let size = 0
        for await (const part of req) {
          size += part.length
          if (size > 16 * 1024 * 1024)
            return json(res, 413, { message: '测试文件限 16 MiB' })
          buffers.push(part)
        }
        const parsed = new Response(Buffer.concat(buffers), {
          headers: { 'Content-Type': req.headers['content-type'] || '' },
        })
        const form = await parsed.formData()
        const file = form.get('file')
        if (!file || typeof file.arrayBuffer !== 'function')
          return json(res, 400, { message: '缺少 file 字段' })
        const bytes = Buffer.from(await file.arrayBuffer())
        const receipt = createHash('sha256')
          .update(
            JSON.stringify([url.searchParams.get('relativePath'), file.name]),
          )
          .update(bytes)
          .digest('hex')
        await mkdir(dir, { recursive: true })
        const path = join(dir, receipt)
        // Concurrent retries produce the same complete object; publish it atomically.
        const tmp = path + '.' + randomUUID()
        try {
          await writeFile(tmp, bytes)
          await rename(tmp, path)
        } finally {
          await rm(tmp, { force: true })
        }
        return json(res, 200, { ok: true, receipt, url: '/files/' + receipt })
      }
      if (
        ['GET', 'HEAD'].includes(req.method) &&
        /^\/files\/[a-f0-9]{64}$/.test(url.pathname)
      ) {
        const data = await readFile(join(dir, url.pathname.slice(7)))
        res.writeHead(200, {
          'Content-Type': 'application/octet-stream',
          'Content-Length': data.length,
        })
        return res.end(req.method === 'HEAD' ? undefined : data)
      }
      return json(res, 404, { message: '未找到' })
    } catch (e) {
      return json(res, e.code === 'ENOENT' ? 404 : 400, { message: '接收失败' })
    }
  })
}
if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(process.argv[1]).href
) {
  const dir = fileURLToPath(new URL('../.local/receipts/', import.meta.url))
  const port = Number(process.env.UPLOAD_PORT || 18766)
  receiver(dir).listen(port, '127.0.0.1', () =>
    console.log('本地上传接收端 http://127.0.0.1:' + port),
  )
}
