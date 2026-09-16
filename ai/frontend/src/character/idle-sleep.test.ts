import assert from 'node:assert/strict'
import test from 'node:test'
import { IdleBehaviorController } from './IdleBehaviorController.ts'
import { AmbientPerformanceEngine, type AmbientPerformanceChannel } from './performance/AmbientPerformanceEngine.ts'

test('long calm idle drifts into drowsiness then sleep, and wakes on interruption', () => {
  const idle = new IdleBehaviorController()
  idle.configureSleep(2, 3) // 测试用短阈值：2s 起困，3s 入睡
  const focus = { head: 0, body: 0, gaze: 0 }

  let asleepEyeClose = 0
  for (let i = 0; i < 80; i++) {
    idle.update(0.1, true, focus)
    asleepEyeClose = idle.getSnapshot().eyeClose
  }
  // 8s calm with a 3s asleep threshold: sleepAmount ~0.83 → eyelids near shut
  assert.ok(idle.getSnapshot().sleepAmount > 0.8, `sleepAmount ${idle.getSnapshot().sleepAmount}`)
  assert.ok(asleepEyeClose > 0.7, `asleep eyeClose ${asleepEyeClose}`)
  // head settles to one side while dozing
  assert.ok(Math.abs(idle.getSnapshot().headZ) > 2, `sleep head settle ${idle.getSnapshot().headZ}`)

  // interruption (speech/interaction closes the idle gate) wakes her quickly
  for (let i = 0; i < 40; i++) idle.update(0.1, false, focus)
  assert.ok(
    idle.getSnapshot().sleepAmount < 0.2,
    `sleepAmount after wake ${idle.getSnapshot().sleepAmount}`,
  )
})

test('idle never produces a forward body pitch (no 大前倾)', () => {
  const idle = new IdleBehaviorController()
  const focus = { head: 0, body: 0, gaze: 0 }
  let minY = 0
  // 120s of idle: below the default drowsy threshold, awake the whole time
  for (let i = 0; i < 1200; i++) {
    idle.update(0.1, true, focus)
    minY = Math.min(minY, idle.getSnapshot().bodyY)
  }
  assert.ok(
    minY > -0.9,
    `idle bodyY drifted to ${minY} — forward slouch is banned in idle`,
  )
})

test('autonomous gaze episodes do not block drowsiness (F1 regression)', () => {
  // F1: the autonomous attention layer raises focusWeights during idle —
  // the sleep gate must read USER-driven focus, so her own glances never
  // reset the drowsiness clock.
  const idle = new IdleBehaviorController()
  idle.configureSleep(2, 3)
  const autonomousFocus = { head: 0.5, body: 0, gaze: 0.4 }
  const userDrivenFocus = { head: 0, body: 0, gaze: 0 }
  for (let i = 0; i < 80; i++) idle.update(0.1, true, autonomousFocus, userDrivenFocus)
  assert.ok(idle.getSnapshot().sleepAmount > 0.8,
    `sleep blocked by autonomous focus: ${idle.getSnapshot().sleepAmount}`)

  // user-driven focus (mouse/interaction) still blocks sleep immediately
  const awake = new IdleBehaviorController()
  awake.configureSleep(2, 3)
  const userPresent = { head: 0.6, body: 0.2, gaze: 0.6 }
  for (let i = 0; i < 40; i++) awake.update(0.1, true, userPresent, userPresent)
  assert.equal(awake.getSnapshot().sleepAmount, 0,
    `sleep accumulated under user-driven focus: ${awake.getSnapshot().sleepAmount}`)
})

test('deep sleep keeps life signals: ear twitches, head drift, breath — no statue', () => {
  // 真机反馈"睡着像死了一样"：深睡期必须有不自主微动，但幅度受控
  // （禁局部快抖——包络平滑、头/身移速 ≤ ~3°/s）。
  const idle = new IdleBehaviorController()
  idle.setMotionStyle({ seed: 424242 })
  idle.configureSleep(2, 3)
  const focus = { head: 0, body: 0, gaze: 0 }
  let earPeak = 0
  let earEvents = 0
  let inEarEvent = false
  let headZmin = 99, headZmax = -99
  let bodyXmin = 99, bodyXmax = -99
  for (let i = 0; i < 900; i++) { // 90s：~6s 后进入深睡，抽动节奏 6-16s
    idle.update(0.1, true, focus)
    const s = idle.getSnapshot()
    const ear = Math.max(Math.abs(s.earLeftForward), Math.abs(s.earRightForward))
    // Thresholds are in REAL parameter units: the moc range of Param239/250 is
    // -1..1 (read from the model: __SOULLINK_MODEL_CAPABILITY__.parameters), so
    // the previous >1 / <=6.5 bounds were measuring how much the twitch WROTE,
    // not how far the ear moved — every twitch pinned the channel at its stop.
    if (ear > 0.2 && !inEarEvent) { earEvents += 1; inEarEvent = true }
    if (ear < 0.05) inEarEvent = false
    earPeak = Math.max(earPeak, ear)
    headZmin = Math.min(headZmin, s.headZ)
    headZmax = Math.max(headZmax, s.headZ)
    bodyXmin = Math.min(bodyXmin, s.bodyX)
    bodyXmax = Math.max(bodyXmax, s.bodyX)
  }
  assert.ok(earEvents >= 2, `expected ≥2 ear twitch episodes in 90s deep sleep, got ${earEvents}`)
  assert.ok(earPeak <= 1.0, `ear twitch past the real range: ${earPeak.toFixed(2)}`)
  // 头部在 ±7° 静态睡姿之上仍有漂移/深移活动，不是钉死的
  assert.ok(headZmax - headZmin > 1.0,
    `deep-sleep headZ frozen: span ${(headZmax - headZmin).toFixed(2)}°`)
  assert.ok(bodyXmax - bodyXmin > 0.3,
    `deep-sleep bodyX frozen: span ${(bodyXmax - bodyXmin).toFixed(2)}°`)
})

test('sleep twitches never fire while awake', () => {
  const idle = new IdleBehaviorController()
  idle.setMotionStyle({ seed: 424242 })
  const focus = { head: 0, body: 0, gaze: 0 }
  let earPeak = 0
  for (let i = 0; i < 600; i++) { // 60s 清醒闲置（低于默认 150s 起困阈值）
    idle.update(0.1, true, focus)
    const s = idle.getSnapshot()
    earPeak = Math.max(earPeak, Math.abs(s.earLeftForward), Math.abs(s.earRightForward))
  }
  assert.equal(earPeak, 0, `ear twitch leaked into awake idle: ${earPeak.toFixed(2)}°`)
})

test('deep-sleep tail drifts slowly instead of awake-wag or freeze', () => {
  const engine = new AmbientPerformanceEngine(7)
  engine.configure({ seed: 7 })
  engine.configureSleep(2, 3)
  const input = {
    vad: { valence: 0, arousal: 0, dominance: 0 },
    audioLevel: 0,
    enabled: true,
    blockedChannels: new Set<AmbientPerformanceChannel>(),
    tracking: {},
  }
  let earPeak = 0
  let bodyYmin = 99, bodyYmax = -99
  const crossings = { count: 0, last: 0, armed: false }
  for (let i = 0; i < 7200; i++) { // 120s @60fps；~10s 后深睡
    const frame = engine.update(1 / 60, input)
    const tail = frame.values['tail.z'] ?? 0
    // 深睡窗 [60s,120s] 内计 tail.z 过零（带迟滞防抖）
    if (i * (1 / 60) >= 60) {
      if (!crossings.armed) { crossings.last = tail; crossings.armed = true }
      else if (crossings.last <= -0.02 && tail >= 0.02) { crossings.count += 1; crossings.last = tail }
      else if (crossings.last >= 0.02 && tail <= -0.02) { crossings.count += 1; crossings.last = tail }
      else if (Math.abs(tail) > Math.abs(crossings.last)) crossings.last = tail
    }
    earPeak = Math.max(
      earPeak,
      Math.abs(frame.values['ear.left.forward'] ?? 0),
      Math.abs(frame.values['ear.right.forward'] ?? 0),
    )
    bodyYmin = Math.min(bodyYmin, frame.values['body.y'] ?? 0)
    bodyYmax = Math.max(bodyYmax, frame.values['body.y'] ?? 0)
  }
  // 慢漂：深睡 60s 内过零 2-8 次（清醒节拍 ~22 次，冻住为 0）
  assert.ok(crossings.count >= 2 && crossings.count <= 8,
    `deep-sleep tail crossings ${crossings.count} — must drift slowly, not wag or freeze`)
  // 耳抽动透过引擎帧到达模型逻辑层
  // 0.5 of the -1..1 range is a clearly readable ear move (calibration doc).
  assert.ok(earPeak > 0.5, `no ear twitch reached engine output: peak ${earPeak.toFixed(2)}`)
  // 呼吸起伏仍在（谷底不越 -0.9 前倾线由审计脚本守）
  assert.ok(bodyYmax - bodyYmin > 0.6,
    `sleep breath bob vanished: span ${(bodyYmax - bodyYmin).toFixed(2)}`)
})
