import ExcelJS from 'exceljs'

export const demoStations = ['A', 'B', 'C', 'D', 'E', 'F']
export const defaultConfig = {
  mode: 'virtual',
  requiredSSID: '演练专网',
  virtualSSID: '演练专网',
  iface: 'en0',
  key: 'A',
  captcha500: false,
  query500: false,
  empty: false,
  delay: 0,
}
export function validConfig(c) {
  return (
    ['virtual', 'mac'].includes(c.mode) &&
    typeof c.requiredSSID === 'string' &&
    !!c.requiredSSID.trim() &&
    c.requiredSSID.length <= 64 &&
    typeof c.virtualSSID === 'string' &&
    c.virtualSSID.length <= 64 &&
    /^en\d+$/.test(c.iface) &&
    [...demoStations, ''].includes(c.key) &&
    ['captcha500', 'query500', 'empty'].every(
      (k) => typeof c[k] === 'boolean',
    ) &&
    Number.isInteger(c.delay) &&
    c.delay >= 0 &&
    c.delay <= 10000
  )
}

export function queryData(scope, date, station) {
  const owner = scope === 'private' ? station : '公有'
  const offset =
    scope === 'private' ? 10 * (demoStations.indexOf(station) + 1) : 0
  const seed = Number(date.slice(-2))
  return {
    scope,
    date,
    owner,
    rows: Array.from({ length: 6 }, (_, n) => ({
      hour: String(n * 4).padStart(2, '0') + ':00',
      amount: 50 + seed + offset + n * 3,
    })),
  }
}

export async function workbook(data) {
  const book = new ExcelJS.Workbook()
  book.creator = '本地交易模拟站'
  book.created = book.modified = new Date('2020-01-01T00:00:00Z')
  const sheet = book.addWorksheet('查询结果')
  sheet.columns = [
    { header: '归属', key: 'owner', width: 14 },
    { header: '业务日期', key: 'date', width: 16 },
    { header: '时刻', key: 'hour', width: 12 },
    { header: '电量（MWh）', key: 'amount', width: 18 },
  ]
  data.rows.forEach((row) =>
    sheet.addRow({ ...row, owner: data.owner, date: data.date }),
  )
  return book.xlsx.writeBuffer()
}
