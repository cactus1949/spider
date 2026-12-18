import { execFile } from 'node:child_process'
import { promisify } from 'node:util'

const run = promisify(execFile)
export async function macSSID(iface) {
  if (process.platform !== 'darwin' || !/^en\d+$/.test(iface)) return ''
  try {
    const { stdout } = await run(
      '/usr/sbin/networksetup',
      ['-getairportnetwork', iface],
      { timeout: 1800, env: { ...process.env, LANG: 'C', LC_ALL: 'C' } },
    )
    const name =
      stdout.trim().match(/^Current Wi-Fi Network:\s*(.+)$/)?.[1] || ''
    return ['<redacted>', '(null)'].includes(name) ? '' : name
  } catch {
    return ''
  }
}
