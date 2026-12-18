import test from 'node:test'
import assert from 'node:assert/strict'
import { once } from 'node:events'
import { fileURLToPath } from 'node:url'
import express from 'express'
import { chromium } from 'playwright'
import { createPortal } from '../server/app.mjs'

test('独立浏览器完成登录、日期查询、Ant 公告、图表和附件；换日及空列表清理旧结果', async (t) => {
  const codes = ['K6VF', 'W7PD', 'T3MX']
  const web = createPortal({ makeCode: () => codes.shift() })
  web.use(express.static(fileURLToPath(new URL('../dist/', import.meta.url))))
  const server = web.listen(0, '127.0.0.1')
  await once(server, 'listening')
  t.after(() => {
    server.closeAllConnections()
    return new Promise((resolve) => server.close(resolve))
  })
  const url = 'http://127.0.0.1:' + server.address().port
  const browser = await chromium.launch({
    channel: process.env.BROWSER_CHANNEL || undefined,
  })
  t.after(() => browser.close())
  const page = await browser.newPage()
  page.setDefaultTimeout(8000)
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto(url)
  await page.getByRole('button', { name: '演练配置' }).click()
  assert(await page.getByText('允许访问的 5G 专网 SSID').isVisible())
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: '进入登录页' }).click()
  await page.locator('.captcha img').waitFor()
  const first = await page.locator('.captcha img').getAttribute('src')
  await page.getByRole('button', { name: /换一张/ }).click()
  await page.locator('.captcha img').waitFor()
  const second = await page.locator('.captcha img').getAttribute('src')
  assert.notEqual(second, first)
  await page.locator('#mock-pin').fill('DEMO')
  await page.locator('#mock-code').fill('K6VF')
  await page.locator('#mock-login').click()
  await page.getByRole('alert').filter({ hasText: '验证码有误' }).waitFor()
  await page.locator('.captcha img').waitFor()
  assert.notEqual(
    await page.locator('.captcha img').getAttribute('src'),
    second,
  )
  assert.equal(await page.locator('#mock-pin').inputValue(), 'DEMO')
  assert.equal(await page.locator('#mock-code').inputValue(), '')
  await page.locator('#mock-code').fill('t3mx')
  await page.locator('#mock-login').click()
  await page.locator('#market-query').click()
  await page.locator('#market-export').waitFor()
  const dateInput = page.locator('#market-date')
  const oldDate = await dateInput.inputValue()
  await dateInput.click()
  await page
    .locator(
      '.el-picker-panel:visible td.available:not(.current):not(.prev-month):not(.next-month)',
    )
    .first()
    .click()
  assert.notEqual(await dateInput.inputValue(), oldDate)
  assert.equal(await page.locator('#market-export').count(), 0)
  await page.locator('#market-query').click()
  await page.locator('#market-export').waitFor()
  await page.getByRole('link', { name: '市场公告', exact: true }).click()
  const search = page.locator('form .ant-btn')
  await search.click()
  const link = page.locator('tr.ant-table-row td a')
  await link.click()
  await page.locator('[role=img] canvas').waitFor()
  const downloading = page.waitForEvent('download')
  await page.getByText('下载日报附件').click()
  assert.match(
    (await downloading).suggestedFilename(),
    /^notice-common-.*\.xlsx$/,
  )
  await page.request.post(url + '/api/config', {
    data: { empty: true, delay: 100 },
  })
  await search.click()
  await page.getByText('暂无公告').waitFor()
  assert.equal(await link.count(), 0)
  assert.equal(await page.getByText('下载日报附件').count(), 0)
  assert.deepEqual(errors, [])
})
