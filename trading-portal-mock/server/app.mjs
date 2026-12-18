import express from 'express'
import { randomBytes } from 'node:crypto'
import { setTimeout as sleep } from 'node:timers/promises'
import { macSSID } from './network.mjs'
import { captchaImage, nextCode } from './captcha.mjs'
import {
  defaultConfig,
  validConfig,
  queryData,
  workbook,
  stationProfiles,
  pinToStation,
} from './market.mjs'

const id = () => randomBytes(18).toString('hex')
const cookie = (req, key) =>
  req.headers.cookie
    ?.split('; ')
    .find((x) => x.startsWith(key + '='))
    ?.slice(key.length + 1)
const options = { httpOnly: true, sameSite: 'strict', path: '/' }
const throwHttp = (status, message, code) => {
  throw Object.assign(new Error(message), { status, code })
}
const endpoint = (fn) => (req, res, next) =>
  Promise.resolve(fn(req, res)).catch(next)

export function createPortal({
  saved = {},
  save = () => {},
  readSSID = macSSID,
  makeCode = nextCode,
} = {}) {
  const app = express()
  app.disable('x-powered-by')
  let cfg = { ...defaultConfig, ...saved }
  if (!validConfig(cfg)) throw new Error('本地演练配置无效')
  let generation = 0
  const sessions = new Map(),
    challenges = new Map()
  const workbenchSlots = stationProfiles.map((s) => ({
    slot: s.slot,
    id: s.slot,
    code: s.code,
    name: s.name,
    ssid: s.ssid,
    present: true,
    ukeyPresent: true,
    wifiOnline: true,
    rssi: -42,
    charging: false,
    pressing: false,
    fault: false,
    lastWakeAt: '',
  }))
  const workbenchEvents = []
  function logWorkbenchEvent(msg) {
    const ts = new Date().toTimeString().slice(0, 8)
    workbenchEvents.push(`[${ts}] ${msg}`)
    if (workbenchEvents.length > 50) workbenchEvents.shift()
  }
  function invalidate() {
    generation++
    sessions.clear()
    challenges.clear()
  }
  async function network() {
    const version = generation
    const current =
      cfg.mode === 'virtual' ? cfg.virtualSSID : await readSSID(cfg.iface)
    const ready =
      !!current && current === cfg.requiredSSID && version === generation
    if (!ready && (sessions.size || challenges.size)) invalidate()
    return { current, ready }
  }
  async function requireAccess() {
    const { ready } = await network()
    if (!ready) throwHttp(403, '请连接指定的测试专网')
    if (!cfg.key) throwHttp(409, '模拟 UKey 已拔出')
  }
  async function session(req) {
    await requireAccess()
    const value = sessions.get(cookie(req, 'demo_session'))
    if (!value || value.station !== cfg.key)
      throwHttp(401, '请使用当前模拟 UKey 登录')
    return value
  }
  app.use(
    '/api',
    (req, res, next) => {
      res.set('Cache-Control', 'no-store')
      if (
        req.method === 'POST' &&
        (!req.is('application/json') ||
          (req.headers.origin &&
            req.headers.origin !== 'http://' + req.headers.host))
      )
        return res.status(403).json({ message: '仅接受本地同源 JSON 操作' })
      next()
    },
    express.json({ limit: '8kb' }),
  )
  app.get(
    '/api/state',
    endpoint(async (req, res) => {
      const net = await network()
      res.json({
        config: cfg,
        network: net,
        station: sessions.get(cookie(req, 'demo_session'))?.station || null,
      })
    }),
  )
  app.post(
    '/api/config',
    endpoint(async (req, res) => {
      const updated = { ...cfg, ...req.body }
      if (
        Object.keys(req.body).some((k) => !(k in defaultConfig)) ||
        !validConfig(updated)
      )
        throwHttp(400, '请检查配置值')
      save(updated)
      if (
        ['mode', 'requiredSSID', 'virtualSSID', 'iface', 'key'].some(
          (k) => updated[k] !== cfg[k],
        )
      )
        invalidate()
      cfg = updated
      res.json({ ok: true })
    }),
  )
  app.get(
    '/api/captcha',
    endpoint(async (req, res) => {
      await requireAccess()
      if (cfg.captcha500) throwHttp(500, '演练故障：验证码接口错误')
      const now = Date.now()
      for (const [k, v] of challenges) if (v.expires < now) challenges.delete(k)
      const previous = challenges.get(req.query.previous)
      const code =
        req.query.fixture === 'workflow' ? '4826' : makeCode(previous?.code)
      const image = captchaImage(code)
      challenges.delete(req.query.previous)
      const key = id()
      challenges.set(key, { code, expires: now + 300000 })
      res.cookie('demo_challenge', key, options)
      res.json({ id: key, image })
    }),
  )
  app.get('/api/stations', (req, res) => {
    res.json({ stations: stationProfiles })
  })
  app.post(
    '/api/login',
    endpoint(async (req, res) => {
      await requireAccess()
      const rawPin = String(req.body.pin ?? '').trim()
      const mappedStation = pinToStation[rawPin] || null
      if (rawPin !== 'DEMO' && !mappedStation)
        throwHttp(
          401,
          '证书密码（PIN）错误，请填写场站 PIN（111111~666666）或 DEMO',
        )
      const key = req.body.challengeId ?? cookie(req, 'demo_challenge')
      const challenge = challenges.get(key)
      if (!challenge || challenge.used || challenge.expires <= Date.now())
        throwHttp(401, '验证码已失效，请输入新图中的字符', 'captcha')
      challenge.used = true
      if (
        String(req.body.code ?? '')
          .trim()
          .toUpperCase() !== challenge.code
      )
        throwHttp(401, '验证码有误，请输入新图中的字符', 'captcha')
      const targetStation = mappedStation || cfg.key
      if (mappedStation && cfg.key !== mappedStation) {
        cfg = { ...cfg, key: mappedStation }
      }
      sessions.delete(cookie(req, 'demo_session'))
      const token = id()
      sessions.set(token, { station: targetStation, query: null })
      res.cookie('demo_session', token, options).json({ station: targetStation })
    }),
  )
  app.post('/api/logout', (req, res) => {
    sessions.delete(cookie(req, 'demo_session'))
    res.clearCookie('demo_session', options).json({ ok: true })
  })
  app.post(
    '/api/query',
    endpoint(async (req, res) => {
      const user = await session(req),
        ticket = id()
      const { scope, date } = req.body
      if (
        !['public', 'private', 'notice'].includes(scope) ||
        !/^\d{4}-\d{2}-\d{2}$/.test(date) ||
        Number.isNaN(Date.parse(date)) ||
        new Date(date).toISOString().slice(0, 10) !== date
      )
        throwHttp(400, '业务日期或查询类型无效')
      user.pending = ticket
      user.query = null
      await sleep(cfg.delay)
      await session(req)
      if (ticket !== user.pending) throwHttp(409, '已有更新的查询')
      if (cfg.query500) throwHttp(500, '演练故障：查询接口错误')
      const result = queryData(scope, date, user.station)
      if (cfg.empty) result.rows = []
      user.query = { ticket, result }
      res.json({ ticket, ...result })
    }),
  )
  app.get(
    '/api/export/:ticket',
    endpoint(async (req, res) => {
      const user = await session(req),
        q = user.query
      if (!q || q.ticket !== req.params.ticket || !q.result.rows.length)
        throwHttp(409, '请先查询有效数据')
      const { scope, owner, date } = q.result
      const blob = await workbook(q.result)
      await session(req)
      if (user.query !== q) throwHttp(409, '查询结果已更新')
      res
        .attachment(
          scope +
            '-' +
            (owner === '公有' ? 'common' : owner) +
            '-' +
            date +
            '.xlsx',
        )
        .send(Buffer.from(blob))
    }),
  )
  app.use('/api', (req, res) =>
    res.status(404).json({ message: '未知测试接口' }),
  )

  // ---- 内置虚拟 6 槽工作站 API（对齐 ESP32 WifiRack / WorkbenchClient 协议） ----
  const wbRouter = express.Router()
  wbRouter.use((req, res, next) => {
    res.set('Cache-Control', 'no-store')
    next()
  })
  wbRouter.use(express.json({ limit: '32kb' }))
  wbRouter.get('/status', (req, res) => {
    res.json({
      ok: true,
      mode: 'mock_workbench',
      transport: 'http',
      busVolts: 5.08,
      slots: workbenchSlots.map((s) => ({ ...s })),
      events: [...workbenchEvents],
    })
  })
  wbRouter.post('/slot/:id/charge', (req, res) => {
    const slotId = Number(req.params.id)
    const target = workbenchSlots.find((s) => s.slot === slotId)
    if (!target) return res.status(404).json({ ok: false, message: '槽位不存在' })
    target.charging = Boolean(req.body?.on ?? true)
    logWorkbenchEvent(`槽${slotId}(${target.ssid}) 磁吸供电 -> ${target.charging ? '开启' : '关闭'}`)
    res.json({ ok: true, slotId, charging: target.charging, slot: { ...target } })
  })
  wbRouter.post('/slot/:id/:action', (req, res) => {
    const slotId = Number(req.params.id)
    const action = String(req.params.action || '')
    if (!['online', 'sleep'].includes(action))
      return res.status(400).json({ ok: false, message: 'action 必须为 online 或 sleep' })
    const target = workbenchSlots.find((s) => s.slot === slotId)
    if (!target) return res.status(404).json({ ok: false, message: '槽位不存在' })
    target.wifiOnline = action === 'online'
    logWorkbenchEvent(`演练控制台设置 槽${slotId}(${target.ssid}) -> ${target.wifiOnline ? '在线' : '休眠'}`)
    res.json({ ok: true, slot: { ...target } })
  })
  const handleWake = (prewake) =>
    endpoint(async (req, res) => {
      const ssid = String(req.body?.ssid || '').trim()
      const name = String(req.body?.name || '').trim()
      const slotNum = Number(req.body?.slot || 0)
      const target = workbenchSlots.find(
        (s) =>
          (slotNum && s.slot === slotNum) ||
          (ssid && s.ssid === ssid) ||
          (name && s.name === name),
      )
      if (!target) {
        logWorkbenchEvent(`收到${prewake ? '预' : ''}唤醒请求 ${ssid || name}：未找到匹配槽位`)
        return res.json({
          ok: false,
          done: true,
          online: false,
          status: 'not_found',
          targetSsid: ssid,
          ssid,
          slotId: 0,
          message: `工作站未找到热点 ${ssid || name}`,
        })
      }
      const wasOnline = target.wifiOnline
      if (!wasOnline) {
        target.pressing = true
        await sleep(80)
        target.pressing = false
        target.wifiOnline = true
        target.lastWakeAt = new Date().toTimeString().slice(0, 8)
        logWorkbenchEvent(`EXE 触发${prewake ? '预' : ''}唤醒 槽${target.slot}(${target.ssid}) -> 唤醒成功上线`)
      } else {
        logWorkbenchEvent(`EXE 查询 槽${target.slot}(${target.ssid}) -> 已在线`)
      }
      res.json({
        ok: true,
        done: true,
        online: true,
        status: wasOnline ? 'already_online' : 'woke',
        targetSsid: target.ssid,
        ssid: target.ssid,
        slotId: target.slot,
        slot_id: target.slot,
        rssi: target.rssi,
        message: wasOnline
          ? `槽${target.slot}(${target.ssid}) 已在线`
          : `槽${target.slot}(${target.ssid}) 已唤醒上线`,
      })
    })
  wbRouter.post('/wake', handleWake(false))
  wbRouter.post('/prewake', handleWake(true))
  wbRouter.post('/wake-all', (req, res) => {
    const ts = new Date().toTimeString().slice(0, 8)
    for (const s of workbenchSlots) {
      s.wifiOnline = true
      s.lastWakeAt = ts
    }
    logWorkbenchEvent('全部 6 槽已唤醒上线')
    res.json({ ok: true, done: true, status: 'woke', slots: workbenchSlots.map((s) => ({ ...s })) })
  })
  wbRouter.post('/sleep-all', (req, res) => {
    for (const s of workbenchSlots) s.wifiOnline = false
    logWorkbenchEvent('全部 6 槽已设为休眠')
    res.json({ ok: true, done: true, slots: workbenchSlots.map((s) => ({ ...s })) })
  })
  wbRouter.post('/discover', (req, res) => {
    logWorkbenchEvent('执行全槽动态认槽：6/6 槽位已识别')
    res.json({ ok: true, done: true, status: 'done', slots: workbenchSlots.map((s) => ({ ...s })) })
  })
  const handleSync = (req, res) => {
    const profiles = Array.isArray(req.body?.profiles) ? req.body.profiles : []
    profiles.slice(0, workbenchSlots.length).forEach((item, idx) => {
      if (!item || typeof item !== 'object') return
      const ssid = String(item.wifiSsid || item.ssid || '').trim()
      const name = String(item.name || '').trim()
      if (ssid) workbenchSlots[idx].ssid = ssid
      if (name) workbenchSlots[idx].name = name
    })
    logWorkbenchEvent(`已同步 ${profiles.length} 条场站档案到虚拟工作站`)
    res.json({ ok: true, synced: profiles.length, count: profiles.length })
  }
  wbRouter.post('/sync-profiles', handleSync)
  wbRouter.post('/profiles/sync', handleSync)
  app.use('/workbench/api', wbRouter)

  app.use((err, req, res, next) =>
    res
      .status(err.status || 500)
      .json({ message: err.message, code: err.code }),
  )
  return app
}
