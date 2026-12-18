import test from 'node:test'
import assert from 'node:assert/strict'
import { once } from 'node:events'
import ExcelJS from 'exceljs'
import { createPortal } from '../server/app.mjs'

async function setup(t, options) {
  const server = createPortal(options).listen(0, '127.0.0.1')
  await once(server, 'listening')
  t.after(() => new Promise((resolve) => server.close(resolve)))
  const base = 'http://127.0.0.1:' + server.address().port + '/api/'
  const jar = new Map()
  async function request(path, data) {
    const res = await fetch(base + path, {
      method: data === undefined ? 'GET' : 'POST',
      headers: {
        'Content-Type': 'application/json',
        Cookie: [...jar].map(([k, v]) => k + '=' + v).join('; '),
      },
      body: data === undefined ? undefined : JSON.stringify(data),
    })
    for (const cookie of res.headers.getSetCookie()) {
      const [k, v] = cookie.split(';')[0].split('=')
      jar.set(k, v)
    }
    return res
  }
  async function login() {
    assert.equal((await request('captcha?fixture=workflow')).status, 200)
    assert.equal(
      (await request('login', { pin: 'DEMO', code: '4826' })).status,
      200,
    )
  }
  async function rows(scope) {
    const q = await request('query', { scope, date: '2026-11-02' })
    assert.equal(q.status, 200)
    const { ticket } = await q.json()
    const res = await request('export/' + ticket)
    assert.equal(res.status, 200)
    const book = new ExcelJS.Workbook()
    await book.xlsx.load(Buffer.from(await res.arrayBuffer()))
    return book.worksheets[0]
      .getSheetValues()
      .slice(2)
      .map((row) => row.slice(1))
  }
  return { request, login, rows }
}

test('六把钥匙共用一份市场数据，每站私有文件内有自己的业务日期和电量', async (t) => {
  const { request, login, rows } = await setup(t)
  let common
  const firstAmounts = new Set()
  for (const key of 'ABCDEF') {
    await request('config', { key })
    await login()
    const data = await rows('public')
    if (common) assert.deepEqual(data, common)
    common = data
    const own = await rows('private')
    assert(own.every((r) => r[0] === key && r[1] === '2026-11-02'))
    firstAmounts.add(own[0][3])
  }
  assert.equal(firstAmounts.size, 6)
})

test('拔出、换站和离开专网使旧登录和旧导出失效', async (t) => {
  const { request, login } = await setup(t)
  await login()
  const query = await (
    await request('query', { scope: 'private', date: '2026-11-01' })
  ).json()
  for (const key of ['', 'B']) {
    await request('config', { key })
    assert.notEqual((await request('export/' + query.ticket)).status, 200)
  }
  await login()
  assert.equal((await request('export/' + query.ticket)).status, 409)
  await request('config', { virtualSSID: '办公网' })
  assert.equal((await request('captcha')).status, 403)
  await request('config', { virtualSSID: '演练专网' })
  assert.equal(
    (await request('query', { scope: 'private', date: '2026-11-01' })).status,
    401,
  )
})

test('500、空列表和延迟期间拔钥匙都不能导出上一次的结果', async (t) => {
  const { request, login } = await setup(t)
  await login()
  const data = { scope: 'notice', date: '2026-11-01' }
  const old = await (await request('query', data)).json()
  await request('config', { query500: true })
  assert.equal((await request('query', data)).status, 500)
  assert.equal((await request('export/' + old.ticket)).status, 409)
  await request('config', { query500: false, empty: true })
  const empty = await (await request('query', data)).json()
  assert.deepEqual(empty.rows, [])
  assert.equal((await request('export/' + empty.ticket)).status, 409)
  await request('config', { empty: false, delay: 150 })
  const delayed = request('query', data)
  await new Promise((resolve) => setTimeout(resolve, 25))
  await request('config', { key: '' })
  assert.equal((await delayed).status, 409)
})

test('验证码故障、错误答案和重复提交均阻止登录', async (t) => {
  const { request } = await setup(t)
  await request('config', { captcha500: true })
  assert.equal((await request('captcha')).status, 500)
  await request('config', { captcha500: false })
  await request('captcha?fixture=workflow')
  assert.equal(
    (await request('login', { pin: 'DEMO', code: '9876' })).status,
    401,
  )
  assert.equal(
    (await request('login', { pin: 'DEMO', code: '4826' })).status,
    401,
  )
})

test('验证码和显示它的表单绑定，换图作废旧图，纠正 PIN 可沿用当前图', async (t) => {
  const { request } = await setup(t, {
    makeCode: (last) => (last === 'T7MJ' ? 'D8KQ' : 'T7MJ'),
  })
  const first = await (await request('captcha')).json()
  const otherTab = await (await request('captcha')).json()
  const next = await (await request('captcha?previous=' + first.id)).json()
  assert.notEqual(first.image, next.image)
  const png = Buffer.from(next.image.split(',')[1], 'base64')
  assert.equal(png.subarray(1, 4).toString(), 'PNG')
  assert.equal(png.readUInt32BE(16), 130)
  assert.equal(png.readUInt32BE(20), 48)
  const attempt = (challengeId, code, pin = 'DEMO') =>
    request('login', { challengeId, code, pin })
  assert.equal((await attempt(first.id, 'T7MJ')).status, 401)
  assert.equal((await attempt(otherTab.id, 't7mj')).status, 200)
  assert.equal((await attempt(next.id, 'd8kq', 'other')).status, 401)
  assert.equal((await attempt(next.id, 'd8kq')).status, 200)
  assert.equal((await attempt(next.id, 'd8kq')).status, 401)
})

test('Mac 专网按指定接口读取，测试替身不依赖宿主机的 Wi-Fi', async (t) => {
  let ssid = ''
  const { request, login } = await setup(t, {
    readSSID: async (iface) => {
      assert.equal(iface, 'en7')
      return ssid
    },
  })
  await request('config', {
    mode: 'mac',
    iface: 'en7',
    requiredSSID: '个人热点',
  })
  assert.equal((await request('captcha')).status, 403)
  ssid = '个人热点'
  await login()
  ssid = '办公网'
  assert.equal(
    (await request('query', { scope: 'public', date: '2026-11-01' })).status,
    403,
  )
})
