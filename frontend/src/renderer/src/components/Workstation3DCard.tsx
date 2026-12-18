import { useCallback, useEffect, useRef, useState } from 'react'
import { App as AntApp, Button, Space, Tag, Tooltip } from 'antd'
import { ReloadOutlined, ThunderboltOutlined } from '@ant-design/icons'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js'
import { api } from '../services/api'

interface WorkstationSlot {
  id: number
  name: string
  ssid: string
  present: boolean
  ukeyPresent: boolean
  wifiOnline: boolean
  rssi: number
  charging: boolean
  pressing: boolean
  fault: boolean
}

interface SlotRig {
  wifiGroup: THREE.Group
  wifiBodyMat: THREE.MeshStandardMaterial
  wifiTopLedMat: THREE.MeshStandardMaterial
  wifiChgBarMat: THREE.MeshStandardMaterial
  wifiRings: THREE.Mesh[]
  ukeyGroup: THREE.Group
  ukeyLedMat: THREE.MeshStandardMaterial
  btnCapGroup: THREE.Group
  btnIconMat: THREE.MeshBasicMaterial
  wifiLift: number
  ukeyLift: number
}

function makeDefaultSlots(): WorkstationSlot[] {
  return Array.from({ length: 6 }, (_, i) => ({
    id: i + 1,
    name: `槽位 0${i + 1}`,
    ssid: '',
    present: true,
    ukeyPresent: true,
    wifiOnline: false,
    rssi: -99,
    charging: false,
    pressing: false,
    fault: false
  }))
}

function normalizeSlots(rawSlots: unknown): WorkstationSlot[] {
  const base = makeDefaultSlots()
  if (!Array.isArray(rawSlots)) return base
  for (let i = 0; i < Math.min(6, rawSlots.length); i++) {
    const raw = rawSlots[i] as Record<string, unknown> | null
    if (!raw || typeof raw !== 'object') continue
    const slotNum = Number(raw.slot ?? raw.id ?? i + 1)
    const idx = slotNum >= 1 && slotNum <= 6 ? slotNum - 1 : i
    base[idx] = {
      id: idx + 1,
      name: String(raw.name || `槽位 0${idx + 1}`),
      ssid: String(raw.ssid || ''),
      present: raw.present !== undefined ? Boolean(raw.present) : true,
      ukeyPresent: raw.ukeyPresent !== undefined ? Boolean(raw.ukeyPresent) : Boolean(raw.present ?? true),
      wifiOnline: Boolean(raw.wifiOnline),
      rssi: typeof raw.rssi === 'number' ? raw.rssi : -50,
      charging: Boolean(raw.charging),
      pressing: Boolean(raw.pressing),
      fault: Boolean(raw.fault)
    }
  }
  return base
}

function makeWifiButtonTexture(mode: 'off' | 'green' | 'red'): THREE.CanvasTexture {
  const c = document.createElement('canvas')
  c.width = 160
  c.height = 160
  const ctx = c.getContext('2d')!
  ctx.clearRect(0, 0, 160, 160)

  const cx = 80
  const cy = 104

  if (mode !== 'off') {
    const glow = ctx.createRadialGradient(cx, cy - 16, 4, cx, cy - 16, 62)
    if (mode === 'green') {
      glow.addColorStop(0, 'rgba(16, 230, 148, 0.36)')
      glow.addColorStop(0.55, 'rgba(16, 185, 129, 0.14)')
      glow.addColorStop(1, 'rgba(16, 185, 129, 0)')
    } else {
      glow.addColorStop(0, 'rgba(248, 113, 113, 0.36)')
      glow.addColorStop(0.55, 'rgba(239, 68, 68, 0.14)')
      glow.addColorStop(1, 'rgba(239, 68, 68, 0)')
    }
    ctx.fillStyle = glow
    ctx.fillRect(0, 0, 160, 160)
  }

  const stroke = mode === 'green' ? '#34f5a8' : mode === 'red' ? '#f87171' : '#3a4654'
  ctx.strokeStyle = stroke
  ctx.fillStyle = stroke
  ctx.lineCap = 'round'

  if (mode !== 'off') {
    ctx.shadowColor = mode === 'green' ? '#10b981' : '#ef4444'
    ctx.shadowBlur = 12
  }

  const arcs: Array<[number, number]> = [
    [52, 8.5],
    [35, 8.5],
    [19, 8.0]
  ]
  for (const [r, lw] of arcs) {
    ctx.lineWidth = lw
    ctx.beginPath()
    ctx.arc(cx, cy, r, -Math.PI * 0.77, -Math.PI * 0.23)
    ctx.stroke()
  }
  ctx.beginPath()
  ctx.arc(cx, cy + 4, 6.2, 0, Math.PI * 2)
  ctx.fill()

  const tex = new THREE.CanvasTexture(c)
  tex.needsUpdate = true
  return tex
}

function drawOledCanvas(
  canvas: HTMLCanvasElement,
  online: number,
  present: number,
  busVolts: number,
  timeStr: string
): void {
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.fillStyle = '#07131d'
  ctx.fillRect(0, 0, canvas.width, canvas.height)
  ctx.strokeStyle = 'rgba(56,189,248,0.45)'
  ctx.lineWidth = 3
  ctx.strokeRect(4, 4, canvas.width - 8, canvas.height - 8)
  ctx.fillStyle = '#38bdf8'
  ctx.font = 'bold 20px monospace'
  ctx.fillText('WIFIRACK', 14, 30)
  ctx.fillStyle = '#e0f2fe'
  ctx.font = 'bold 28px monospace'
  ctx.fillText(`ON ${online}/${present}`, 14, 68)
  ctx.fillStyle = '#34d399'
  ctx.font = 'bold 18px monospace'
  ctx.fillText(`${busVolts.toFixed(2)}V  ${timeStr.slice(0, 5)}`, 14, 102)
}

function nowTimeStr(): string {
  const d = new Date()
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

function Rack3DCanvas({
  slots,
  busVolts,
  timeStr
}: {
  slots: WorkstationSlot[]
  busVolts: number
  timeStr: string
}): JSX.Element {
  const mountRef = useRef<HTMLDivElement | null>(null)
  const [webglError, setWebglError] = useState(false)
  const stateRef = useRef({ slots, busVolts, timeStr })
  stateRef.current = { slots, busVolts, timeStr }

  const oledCanvasRef = useRef<HTMLCanvasElement | null>(null)
  const oledTexRef = useRef<THREE.CanvasTexture | null>(null)

  useEffect(() => {
    const c = oledCanvasRef.current
    const t = oledTexRef.current
    if (!c || !t) return
    const present = slots.filter((s) => s.present).length
    const online = slots.filter((s) => s.present && s.wifiOnline).length
    drawOledCanvas(c, online, present, busVolts, timeStr)
    t.needsUpdate = true
  }, [slots, busVolts, timeStr])

  useEffect(() => {
    const container = mountRef.current
    if (!container) return

    let renderer: THREE.WebGLRenderer
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: true,
        powerPreference: 'high-performance'
      })
    } catch {
      setWebglError(true)
      return
    }

    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    renderer.shadowMap.enabled = true
    renderer.shadowMap.type = THREE.PCFSoftShadowMap
    renderer.toneMapping = THREE.ACESFilmicToneMapping
    renderer.toneMappingExposure = 1.04
    renderer.domElement.style.width = '100%'
    renderer.domElement.style.height = '100%'
    renderer.domElement.style.display = 'block'
    container.innerHTML = ''
    container.appendChild(renderer.domElement)

    const scene = new THREE.Scene()
    const camera = new THREE.PerspectiveCamera(34, 2.2, 0.5, 180)
    camera.position.set(-18.5, 22.8, 36.2)

    const controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.dampingFactor = 0.085
    controls.enablePan = false
    controls.minDistance = 30
    controls.maxDistance = 68
    controls.maxPolarAngle = Math.PI * 0.465
    controls.minPolarAngle = 0.14
    controls.target.set(0.0, 4.4, -0.3)
    controls.update()

    // 三点棚拍柔光
    scene.add(new THREE.HemisphereLight(0xffffff, 0xcbd5e1, 1.18))

    const key = new THREE.DirectionalLight(0xffffff, 1.42)
    key.position.set(-8, 38, 12)
    key.castShadow = true
    key.shadow.mapSize.set(1024, 1024)
    key.shadow.radius = 5
    key.shadow.camera.near = 6
    key.shadow.camera.far = 80
    key.shadow.camera.left = -20
    key.shadow.camera.right = 20
    key.shadow.camera.top = 18
    key.shadow.camera.bottom = -18
    key.shadow.bias = -0.0008
    scene.add(key)

    const rim = new THREE.DirectionalLight(0xdbeafe, 0.62)
    rim.position.set(18, 14, -18)
    scene.add(rim)

    const shadowFloor = new THREE.Mesh(
      new THREE.PlaneGeometry(70, 70),
      new THREE.ShadowMaterial({ opacity: 0.07 })
    )
    shadowFloor.rotation.x = -Math.PI / 2
    shadowFloor.position.y = -2.44
    shadowFloor.receiveShadow = true
    scene.add(shadowFloor)

    // 整机根组：1 unit = 10mm，对齐 CAD 物理坐标
    const rack = new THREE.Group()
    scene.add(rack)
    const cxOff = -12.6
    const czOff = 4.1

    const toThreePos = (
      x0: number,
      x1: number,
      yPhys0: number,
      yPhys1: number,
      zPhys0: number,
      zPhys1: number
    ) => ({
      w: x1 - x0,
      h: zPhys1 - zPhys0,
      d: yPhys1 - yPhys0,
      x: (x0 + x1) * 0.5 + cxOff,
      y: (zPhys0 + zPhys1) * 0.5,
      z: -((yPhys0 + yPhys1) * 0.5 - czOff)
    })

    const matCharcoal = new THREE.MeshStandardMaterial({ color: 0x262f37, roughness: 0.62, metalness: 0.12 })
    const matBase = new THREE.MeshStandardMaterial({ color: 0x1e252c, roughness: 0.72, metalness: 0.08 })
    const matFoot = new THREE.MeshStandardMaterial({ color: 0x12161a, roughness: 0.88 })
    const matWhite = new THREE.MeshStandardMaterial({ color: 0xf4f6f9, roughness: 0.38, metalness: 0.04 })
    const matCavity = new THREE.MeshStandardMaterial({ color: 0xcbd5e1, roughness: 0.65 })
    const matDarkSlot = new THREE.MeshStandardMaterial({ color: 0x334155, roughness: 0.5 })
    const matChrome = new THREE.MeshStandardMaterial({ color: 0xe2e8f0, roughness: 0.22, metalness: 0.82 })
    const matBtnCap = new THREE.MeshStandardMaterial({ color: 0x182026, roughness: 0.36, metalness: 0.12 })
    const matOrange = new THREE.MeshStandardMaterial({ color: 0xea7624, roughness: 0.35, metalness: 0.15 })
    const matLid = new THREE.MeshStandardMaterial({ color: 0x3a444f, roughness: 0.48, metalness: 0.1 })
    const matStrip = new THREE.MeshStandardMaterial({ color: 0x11161b, roughness: 0.28, metalness: 0.25 })
    const matUkey = new THREE.MeshStandardMaterial({ color: 0x1e293b, roughness: 0.36, metalness: 0.22 })
    const matMetal = new THREE.MeshStandardMaterial({ color: 0xd1d8e0, roughness: 0.25, metalness: 0.82 })

    const addPart = (
      x0: number,
      x1: number,
      yp0: number,
      yp1: number,
      zp0: number,
      zp1: number,
      mat: THREE.Material,
      radius = 0.14
    ) => {
      const b = toThreePos(x0, x1, yp0, yp1, zp0, zp1)
      const geo =
        radius > 0
          ? new RoundedBoxGeometry(b.w, b.h, b.d, 2, Math.min(radius, b.w * 0.3, b.h * 0.3, b.d * 0.3))
          : new THREE.BoxGeometry(b.w, b.h, b.d)
      const mesh = new THREE.Mesh(geo, mat)
      mesh.position.set(b.x, b.y, b.z)
      mesh.castShadow = true
      mesh.receiveShadow = true
      rack.add(mesh)
      return mesh
    }

    // 1. 底座 + 4 脚垫
    addPart(0, 25.2, -2.6, 10.8, -1.8, 0.0, matBase, 0.22)
    for (const [fx, fy] of [
      [1.8, -1.0],
      [23.4, -1.0],
      [1.8, 9.2],
      [23.4, 9.2]
    ]) {
      const foot = new THREE.Mesh(new THREE.CylinderGeometry(0.62, 0.62, 0.65, 20), matFoot)
      foot.position.set(fx + cxOff, -2.12, -(fy - czOff))
      foot.castShadow = true
      rack.add(foot)
    }

    // 2. 左侧深炭灰电控仓 + OLED + 橙色按帽 + 滑盖
    addPart(0, 4.58, -2.6, 10.8, 0.0, 9.25, matCharcoal, 0.24)
    const oledCanvas = document.createElement('canvas')
    oledCanvas.width = 220
    oledCanvas.height = 128
    oledCanvasRef.current = oledCanvas
    const initPresent = slots.filter((s) => s.present).length
    const initOnline = slots.filter((s) => s.present && s.wifiOnline).length
    drawOledCanvas(oledCanvas, initOnline, initPresent, busVolts, timeStr)
    const oledTex = new THREE.CanvasTexture(oledCanvas)
    oledTexRef.current = oledTex
    const oledPlane = new THREE.Mesh(
      new THREE.PlaneGeometry(2.65, 1.55),
      new THREE.MeshBasicMaterial({ map: oledTex })
    )
    oledPlane.rotation.x = -Math.PI / 2
    oledPlane.rotation.z = Math.PI / 2
    oledPlane.position.set(2.35 + cxOff, 9.27, -(0.8 - czOff))
    rack.add(oledPlane)

    const btnCap = new THREE.Mesh(new THREE.CylinderGeometry(0.42, 0.44, 0.36, 20), matOrange)
    btnCap.position.set(2.1 + cxOff, 9.42, -(3.35 - czOff))
    btnCap.castShadow = true
    rack.add(btnCap)
    addPart(0.85, 3.55, 4.15, 7.7, 9.0, 9.24, matLid, 0.08)

    // 3. 右侧纯白 6 槽主体 + 槽号条 + 7 道竖壁
    addPart(4.64, 25.2, -2.6, 0.0, 0.0, 9.25, matWhite, 0.2)
    addPart(4.64, 25.2, 6.0, 10.8, 0.0, 9.25, matWhite, 0.2)
    addPart(4.64, 25.2, 0.0, 6.0, 0.0, 1.0, matCavity, 0.06)

    const labelCanvas = document.createElement('canvas')
    labelCanvas.width = 1024
    labelCanvas.height = 96
    const lctx = labelCanvas.getContext('2d')!
    lctx.clearRect(0, 0, 1024, 96)
    lctx.fillStyle = '#64748b'
    lctx.font = '700 44px -apple-system, BlinkMacSystemFont, sans-serif'
    lctx.textAlign = 'center'
    lctx.textBaseline = 'middle'
    for (let i = 0; i < 6; i++) {
      const cx = 6.35 + i * 3.3
      const u = ((cx - 4.8) / 20.2) * 1024
      lctx.fillText(`0${i + 1}`, u, 48)
    }
    const labelTex = new THREE.CanvasTexture(labelCanvas)
    const labelStrip = new THREE.Mesh(
      new THREE.PlaneGeometry(20.2, 1.4),
      new THREE.MeshBasicMaterial({ map: labelTex, transparent: true })
    )
    labelStrip.position.set(14.9 + cxOff, 8.2, -(-2.62 - czOff))
    rack.add(labelStrip)

    const wallBounds = [
      [4.64, 5.35],
      [7.35, 8.65],
      [10.65, 11.95],
      [13.95, 15.25],
      [17.25, 18.55],
      [20.55, 21.85],
      [23.85, 25.2]
    ]
    for (const [x0, x1] of wallBounds) {
      addPart(x0, x1, 0.0, 6.0, 0.9, 9.25, matWhite, 0.1)
    }

    const texWifiOff = makeWifiButtonTexture('off')
    const texWifiGreen = makeWifiButtonTexture('green')
    const texWifiRed = makeWifiButtonTexture('red')

    // 4. 六槽动态总成
    const rigs: SlotRig[] = []
    const bezelCylGeo = new THREE.CylinderGeometry(0.76, 0.785, 0.48, 32)
    const bezelChamferGeo = new THREE.CylinderGeometry(0.66, 0.76, 0.1, 32)
    const capBaseGeo = new THREE.CylinderGeometry(0.6, 0.61, 0.14, 32)
    const capDomeGeo = new THREE.SphereGeometry(0.6, 28, 14, 0, Math.PI * 2, 0, Math.PI * 0.46)
    const iconDiscGeo = new THREE.CircleGeometry(0.46, 28)

    for (let i = 0; i < 6; i++) {
      const cx = 6.35 + i * 3.3
      const worldX = cx + cxOff
      const btnZ = -(-1.5 - czOff)

      addPart(cx - 0.94, cx + 0.94, 0.15, 5.85, 0.95, 1.12, matDarkSlot, 0.02)
      addPart(cx - 0.32, cx + 0.32, 7.78, 9.12, 9.22, 9.29, matDarkSlot, 0.01)

      const bezelBody = new THREE.Mesh(bezelCylGeo, matChrome)
      bezelBody.position.set(worldX, 9.25 + 0.24, btnZ)
      bezelBody.castShadow = true
      bezelBody.receiveShadow = true
      rack.add(bezelBody)

      const bezelTop = new THREE.Mesh(bezelChamferGeo, matChrome)
      bezelTop.position.set(worldX, 9.25 + 0.53, btnZ)
      rack.add(bezelTop)

      const btnCapGroup = new THREE.Group()
      btnCapGroup.position.set(worldX, 9.25 + 0.54, btnZ)
      rack.add(btnCapGroup)

      const capBase = new THREE.Mesh(capBaseGeo, matBtnCap)
      capBase.position.y = 0.05
      btnCapGroup.add(capBase)

      const capDome = new THREE.Mesh(capDomeGeo, matBtnCap)
      capDome.scale.set(1, 0.46, 1)
      capDome.position.y = 0.02
      capDome.castShadow = true
      btnCapGroup.add(capDome)

      const btnIconMat = new THREE.MeshBasicMaterial({
        map: texWifiOff,
        transparent: true,
        depthWrite: false,
        toneMapped: false
      })
      const btnIcon = new THREE.Mesh(iconDiscGeo, btnIconMat)
      btnIcon.rotation.x = -Math.PI / 2
      btnIcon.position.y = 0.305
      btnCapGroup.add(btnIcon)

      const wifiGroup = new THREE.Group()
      wifiGroup.position.set(worldX, 0, -(3.0 - czOff))
      rack.add(wifiGroup)

      const wifiBodyMat = new THREE.MeshStandardMaterial({
        color: 0x33465a,
        roughness: 0.38,
        metalness: 0.14,
        transparent: true,
        opacity: 1
      })
      const wifiBody = new THREE.Mesh(new RoundedBoxGeometry(1.76, 9.25, 5.65, 3, 0.34), wifiBodyMat)
      wifiBody.position.y = 5.75
      wifiBody.castShadow = true
      wifiBody.receiveShadow = true
      wifiGroup.add(wifiBody)

      const blackStrip = new THREE.Mesh(new RoundedBoxGeometry(0.1, 6.8, 1.5, 2, 0.03), matStrip)
      blackStrip.position.set(-0.86, 6.4, 0)
      wifiGroup.add(blackStrip)

      const wifiTopLedMat = new THREE.MeshStandardMaterial({
        color: 0x475569,
        emissive: 0x000000,
        emissiveIntensity: 0,
        roughness: 0.22,
        toneMapped: false
      })
      const wifiTopLed = new THREE.Mesh(new THREE.BoxGeometry(0.28, 0.06, 1.15), wifiTopLedMat)
      wifiTopLed.position.set(0, 10.39, -0.3)
      wifiGroup.add(wifiTopLed)

      const wifiChgBarMat = new THREE.MeshStandardMaterial({
        color: 0x475569,
        emissive: 0x000000,
        emissiveIntensity: 0,
        roughness: 0.25,
        toneMapped: false
      })
      const wifiChgBar = new THREE.Mesh(new THREE.BoxGeometry(0.24, 0.06, 0.42), wifiChgBarMat)
      wifiChgBar.position.set(0, 10.39, 1.2)
      wifiGroup.add(wifiChgBar)

      const wifiRings: THREE.Mesh[] = []
      for (let rIdx = 0; rIdx < 2; rIdx++) {
        const ring = new THREE.Mesh(
          new THREE.RingGeometry(0.32, 0.4, 28),
          new THREE.MeshBasicMaterial({
            color: 0x10b981,
            side: THREE.DoubleSide,
            transparent: true,
            opacity: 0,
            depthWrite: false
          })
        )
        ring.rotation.x = -Math.PI / 2
        ring.position.set(0, 10.75, -0.3)
        wifiGroup.add(ring)
        wifiRings.push(ring)
      }

      const ukeyGroup = new THREE.Group()
      ukeyGroup.position.set(worldX, 0, -(8.45 - czOff))
      rack.add(ukeyGroup)

      const ukeyCollar = new THREE.Mesh(new THREE.BoxGeometry(0.46, 0.35, 1.18), matMetal)
      ukeyCollar.position.y = 9.35
      ukeyGroup.add(ukeyCollar)

      const ukeyBody = new THREE.Mesh(new RoundedBoxGeometry(0.92, 4.4, 1.88, 2, 0.2), matUkey)
      ukeyBody.position.y = 11.48
      ukeyBody.castShadow = true
      ukeyBody.receiveShadow = true
      ukeyGroup.add(ukeyBody)

      const ukeyLedMat = new THREE.MeshStandardMaterial({
        color: 0x64748b,
        emissive: 0x000000,
        emissiveIntensity: 0,
        toneMapped: false
      })
      const ukeyLed = new THREE.Mesh(new THREE.CylinderGeometry(0.16, 0.16, 0.06, 16), ukeyLedMat)
      ukeyLed.rotation.z = Math.PI / 2
      ukeyLed.position.set(-0.47, 11.6, 0)
      ukeyGroup.add(ukeyLed)

      rigs.push({
        wifiGroup,
        wifiBodyMat,
        wifiTopLedMat,
        wifiChgBarMat,
        wifiRings,
        ukeyGroup,
        ukeyLedMat,
        btnCapGroup,
        btnIconMat,
        wifiLift: stateRef.current.slots[i]?.present ? 0 : 1,
        ukeyLift: stateRef.current.slots[i]?.ukeyPresent ? 0 : 1
      })
    }

    const resize = () => {
      const w = container.clientWidth || 640
      const h = container.clientHeight || 300
      camera.aspect = w / h
      camera.updateProjectionMatrix()
      renderer.setSize(w, h, false)
    }
    resize()
    const ro = new ResizeObserver(resize)
    ro.observe(container)

    let rafId = 0
    const clock = new THREE.Clock()

    const animate = () => {
      rafId = requestAnimationFrame(animate)
      const t = clock.getElapsedTime()
      controls.update()

      const cur = stateRef.current
      const fastBlinkOn = Math.floor(t / 0.3) % 2 === 0
      const faultBlinkOn = Math.floor(t / 0.7) % 2 === 0

      for (let i = 0; i < 6; i++) {
        const s = cur.slots[i]
        const rig = rigs[i]
        if (!s || !rig) continue

        const targetWifiLift = s.present ? 0 : 1
        rig.wifiLift += (targetWifiLift - rig.wifiLift) * 0.14
        const wakeBounce = s.pressing ? Math.sin(t * 14) * 0.2 : 0
        rig.wifiGroup.visible = rig.wifiLift < 0.98
        rig.wifiGroup.position.y = rig.wifiLift * 6.5 + wakeBounce
        rig.wifiBodyMat.opacity = Math.max(0, 1 - rig.wifiLift * 1.1)

        const targetUkeyLift = s.ukeyPresent ? 0 : 1
        rig.ukeyLift += (targetUkeyLift - rig.ukeyLift) * 0.14
        rig.ukeyGroup.visible = rig.ukeyLift < 0.98
        rig.ukeyGroup.position.y = rig.ukeyLift * 5.2

        rig.btnCapGroup.position.y = 9.25 + 0.54 - (s.pressing ? 0.09 : 0)

        if (!s.present) {
          rig.btnIconMat.map = texWifiOff
          rig.btnIconMat.opacity = 0.55
          rig.wifiTopLedMat.emissiveIntensity = 0
        } else if (s.fault) {
          rig.wifiBodyMat.color.setHex(0x7f2a2a)
          rig.btnIconMat.map = faultBlinkOn ? texWifiRed : texWifiOff
          rig.btnIconMat.opacity = faultBlinkOn ? 1 : 0.6
          rig.wifiTopLedMat.color.setHex(0xef4444)
          rig.wifiTopLedMat.emissive.setHex(0xdc2626)
          rig.wifiTopLedMat.emissiveIntensity = faultBlinkOn ? 0.9 : 0
        } else if (s.pressing) {
          rig.wifiBodyMat.color.setHex(0x215c8a)
          rig.btnIconMat.map = fastBlinkOn ? texWifiGreen : texWifiOff
          rig.btnIconMat.opacity = fastBlinkOn ? 1 : 0.65
          rig.wifiTopLedMat.color.setHex(0x38bdf8)
          rig.wifiTopLedMat.emissive.setHex(0x0284c7)
          rig.wifiTopLedMat.emissiveIntensity = fastBlinkOn ? 0.95 : 0.25
        } else if (s.wifiOnline) {
          rig.wifiBodyMat.color.setHex(0x274760)
          rig.btnIconMat.map = texWifiGreen
          rig.btnIconMat.opacity = 1
          rig.wifiTopLedMat.color.setHex(0x10b981)
          rig.wifiTopLedMat.emissive.setHex(0x059669)
          rig.wifiTopLedMat.emissiveIntensity = 0.85
        } else {
          rig.wifiBodyMat.color.setHex(0x364352)
          rig.btnIconMat.map = texWifiOff
          rig.btnIconMat.opacity = 0.72
          rig.wifiTopLedMat.color.setHex(0x475569)
          rig.wifiTopLedMat.emissive.setHex(0x000000)
          rig.wifiTopLedMat.emissiveIntensity = 0
        }

        if (s.present && s.charging && rig.wifiLift < 0.2) {
          const chgPulse = 0.6 + 0.4 * Math.sin(t * 3.5 + i)
          rig.wifiChgBarMat.color.setHex(0xfbbf24)
          rig.wifiChgBarMat.emissive.setHex(0xd97706)
          rig.wifiChgBarMat.emissiveIntensity = 0.9 * chgPulse
        } else {
          rig.wifiChgBarMat.color.setHex(0x334155)
          rig.wifiChgBarMat.emissive.setHex(0x000000)
          rig.wifiChgBarMat.emissiveIntensity = 0
        }

        rig.wifiRings.forEach((ring, rIdx) => {
          const m = ring.material as THREE.MeshBasicMaterial
          if (s.present && s.wifiOnline && rig.wifiLift < 0.2) {
            const ph = (t * 0.68 + i * 0.25 + rIdx * 0.5) % 1
            ring.visible = true
            const sc = 0.72 + ph * 1.45
            ring.scale.set(sc, sc, 1)
            ring.position.y = 10.65 + ph * 0.95
            m.opacity = (1 - ph) * 0.42
          } else {
            ring.visible = false
          }
        })

        if (s.ukeyPresent && s.present && s.wifiOnline) {
          rig.ukeyLedMat.color.setHex(0x10b981)
          rig.ukeyLedMat.emissive.setHex(0x059669)
          rig.ukeyLedMat.emissiveIntensity = 0.9
        } else {
          rig.ukeyLedMat.color.setHex(0x64748b)
          rig.ukeyLedMat.emissive.setHex(0x000000)
          rig.ukeyLedMat.emissiveIntensity = 0
        }
      }

      renderer.render(scene, camera)
    }
    animate()

    return () => {
      cancelAnimationFrame(rafId)
      ro.disconnect()
      controls.dispose()
      oledTex.dispose()
      labelTex.dispose()
      texWifiOff.dispose()
      texWifiGreen.dispose()
      texWifiRed.dispose()
      renderer.dispose()
    }
  }, [])

  return (
    <div style={{ height: 300, width: '100%', userSelect: 'none', touchAction: 'none' }}>
      {webglError ? (
        <div
          style={{
            height: '100%',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: '#8c95a2',
            fontSize: 13
          }}
        >
          当前环境未开启 WebGL 3D 渲染
        </div>
      ) : (
        <div ref={mountRef} style={{ height: '100%', width: '100%', cursor: 'grab' }} />
      )}
    </div>
  )
}

export default function Workstation3DCard(): JSX.Element {
  const { message } = AntApp.useApp()
  const [slots, setSlots] = useState<WorkstationSlot[]>(() => makeDefaultSlots())
  const [busVolts, setBusVolts] = useState(5.05)
  const [connected, setConnected] = useState(false)
  const [transport, setTransport] = useState('')
  const [loading, setLoading] = useState(false)
  const [wakingSlot, setWakingSlot] = useState<number | null>(null)
  const [timeStr, setTimeStr] = useState(() => nowTimeStr())

  const refreshStatus = useCallback(async (silent = false): Promise<void> => {
    if (!silent) setLoading(true)
    try {
      const res = await api.getWorkbenchStatus()
      if (res.ok && res.data) {
        setSlots(normalizeSlots(res.data.slots))
        if (typeof res.data.busVolts === 'number') setBusVolts(res.data.busVolts)
        setTransport(String(res.data.transport || 'http'))
        setConnected(true)
      } else {
        setConnected(false)
      }
    } catch {
      setConnected(false)
    } finally {
      setTimeStr(nowTimeStr())
      if (!silent) setLoading(false)
    }
  }, [])

  useEffect(() => {
    void refreshStatus(false)
    const timer = window.setInterval(() => {
      void refreshStatus(true)
    }, 5000)
    const onUpdated = (): void => {
      void refreshStatus(false)
    }
    window.addEventListener('settings-updated', onUpdated)
    window.addEventListener('workbench-updated', onUpdated)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('settings-updated', onUpdated)
      window.removeEventListener('workbench-updated', onUpdated)
    }
  }, [refreshStatus])

  const wakeSlot = async (slot: WorkstationSlot): Promise<void> => {
    setWakingSlot(slot.id)
    setSlots((prev) => prev.map((item) => (item.id === slot.id ? { ...item, pressing: true } : item)))
    try {
      const res = await api.wakeWorkbench({
        slot: slot.id,
        ssid: slot.ssid || undefined,
        name: slot.name || undefined,
        wait: true
      })
      if (res.ok) {
        message.success(`槽 0${slot.id}（${slot.ssid || slot.name}）已在线`)
      } else {
        message.warning(res.message || `槽 0${slot.id} 唤醒状态：${res.status}`)
      }
      await refreshStatus(true)
    } catch (err: unknown) {
      message.error(err instanceof Error ? err.message : `唤醒槽 0${slot.id} 失败`)
      setSlots((prev) => prev.map((item) => (item.id === slot.id ? { ...item, pressing: false } : item)))
    } finally {
      setWakingSlot(null)
    }
  }

  const presentCount = slots.filter((s) => s.present).length
  const onlineCount = slots.filter((s) => s.present && s.wifiOnline).length

  return (
    <section className="site-card">
      <div className="site-card-head">
        <div className="site-card-title-wrap">
          <span className="site-card-title">实时 3D 状态</span>
          {connected ? (
            <Tag color="success" bordered={false} style={{ margin: 0 }}>
              已连接{transport ? ` · ${transport.toUpperCase()}` : ''}
            </Tag>
          ) : (
            <Tag bordered={false} style={{ margin: 0 }}>
              离线预览
            </Tag>
          )}
          <Tag bordered={false} color="blue" style={{ margin: 0 }}>
            在线 {onlineCount}/{presentCount}
          </Tag>
          {connected && (
            <Tag bordered={false} style={{ margin: 0 }}>
              {busVolts.toFixed(2)}V
            </Tag>
          )}
        </div>
        <Space size={6}>
          <span style={{ fontSize: 12, color: '#8c95a2' }}>拖拽旋转 · 滚轮缩放</span>
          <Button
            icon={<ReloadOutlined spin={loading} />}
            onClick={() => { void refreshStatus(false) }}
          >
            刷新
          </Button>
        </Space>
      </div>

      <div
        style={{
          background: 'var(--app-canvas-bg, radial-gradient(circle at 50% 35%, #f8fafc 0%, #eef2f7 100%))',
          borderBottom: '1px solid var(--app-border-subtle, #eceee9)'
        }}
      >
        <Rack3DCanvas slots={slots} busVolts={busVolts} timeStr={timeStr} />
      </div>

      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(6, minmax(0, 1fr))',
          gap: 8,
          padding: '12px 14px'
        }}
      >
        {slots.map((slot) => {
          const online = slot.present && slot.wifiOnline
          const dotColor = !slot.present
            ? '#cbd5e1'
            : slot.fault
              ? '#ef4444'
              : slot.pressing
                ? '#38bdf8'
                : online
                  ? '#10b981'
                  : '#94a3b8'
          const statusLabel = !slot.present
            ? '空槽'
            : slot.fault
              ? '故障'
              : slot.pressing
                ? '唤醒中'
                : online
                  ? '在线'
                  : '休眠'
          return (
            <div
              key={slot.id}
              style={{
                background: online ? 'var(--app-success-soft, #f0fdf7)' : 'var(--app-surface-subtle, #f8fafc)',
                border: `1px solid ${online ? 'var(--app-success-border, #bbf7d0)' : 'var(--app-border-subtle, #eceee9)'}`,
                borderRadius: 9,
                padding: '8px 10px',
                display: 'flex',
                flexDirection: 'column',
                gap: 4,
                minWidth: 0
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 4 }}>
                <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--app-text, #1a1d21)' }}>0{slot.id}</span>
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 11.5, color: 'var(--app-text-secondary, #5a6068)' }}>
                  <span
                    style={{
                      width: 7,
                      height: 7,
                      borderRadius: '50%',
                      background: dotColor,
                      display: 'inline-block'
                    }}
                  />
                  {statusLabel}
                </span>
              </div>
              <Tooltip title={slot.ssid || slot.name}>
                <div
                  style={{
                    fontSize: 11.5,
                    color: '#6b7280',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap'
                  }}
                >
                  {slot.ssid || slot.name}
                </div>
              </Tooltip>
              {connected && slot.present && !online && (
                <Button
                  type="link"
                  icon={<ThunderboltOutlined />}
                  loading={wakingSlot === slot.id}
                  style={{ padding: 0, height: 20, justifyContent: 'flex-start', fontSize: 12 }}
                  onClick={() => { void wakeSlot(slot) }}
                >
                  唤醒
                </Button>
              )}
            </div>
          )
        })}
      </div>
    </section>
  )
}
