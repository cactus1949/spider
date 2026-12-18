import express from 'express'
import { randomBytes } from 'node:crypto'
import { setTimeout as sleep } from 'node:timers/promises'
import { macSSID } from './network.mjs'
import { captchaImage, nextCode } from './captcha.mjs'
import { defaultConfig, validConfig, queryData, workbook } from './market.mjs'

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
  app.post(
    '/api/login',
    endpoint(async (req, res) => {
      await requireAccess()
      if (req.body.pin !== 'DEMO') throwHttp(401, '测试 PIN 有误，请输入 DEMO')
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
      sessions.delete(cookie(req, 'demo_session'))
      const token = id()
      sessions.set(token, { station: cfg.key, query: null })
      res.cookie('demo_session', token, options).json({ station: cfg.key })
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
  app.use((err, req, res, next) =>
    res
      .status(err.status || 500)
      .json({ message: err.message, code: err.code }),
  )
  return app
}
