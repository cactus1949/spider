import { randomInt } from 'node:crypto'
import { createCanvas } from '@napi-rs/canvas'

const alphabet = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ'
const inks = ['#0078bb', '#154993', '#a24288', '#e47e08', '#25803c', '#12375c']
const pick = (values) => values[randomInt(values.length)]

export function nextCode(previous) {
  let code
  do {
    code = Array.from({ length: 4 }, () => pick(alphabet)).join('')
  } while (code === previous)
  return code
}

// Match the dimensions and outlined lettering of the saved portal samples.
export function captchaImage(code) {
  const canvas = createCanvas(130, 48)
  const ctx = canvas.getContext('2d')
  ctx.fillStyle = '#fff'
  ctx.fillRect(0, 0, 130, 48)
  ctx.lineJoin = 'round'
  for (let n = 0; n < 2; n++) {
    ctx.strokeStyle = pick(inks)
    ctx.lineWidth = 1.4
    ctx.beginPath()
    ctx.moveTo(3, randomInt(7, 42))
    ctx.bezierCurveTo(
      36,
      randomInt(0, 46),
      86,
      randomInt(0, 46),
      127,
      randomInt(7, 42),
    )
    ctx.stroke()
  }
  for (const [i, char] of [...code].entries()) {
    ctx.save()
    ctx.translate(18 + 31 * i, 26 + randomInt(-3, 4))
    ctx.rotate((randomInt(-15, 16) * Math.PI) / 180)
    ctx.font = 'bold 30px Arial, sans-serif'
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    ctx.strokeStyle = pick(inks)
    ctx.lineWidth = 1.6
    ctx.strokeText(char, 0, 1)
    ctx.restore()
  }
  return (
    'data:image/png;base64,' + canvas.toBuffer('image/png').toString('base64')
  )
}
