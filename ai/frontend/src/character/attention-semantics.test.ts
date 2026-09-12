// What each `attention` value actually DOES — the semantics were only implied by
// the code, and they are the reason the LLM's `attention` field is decorative.
//
// `AttentionController.update()` (:38, :42) owns attention only for `screen` and
// `away`; `user` and `neutral` both produce weight 0, i.e. "hand gaze back to
// pointer tracking". Measured 2026-09-12: the model emitted `user` on 500/500
// production turns, and `user` is the default — so the field changes nothing.
// The two values that DO something are already produced deterministically
// locally: `thinking` activity sets `away` for 2400ms
// (`performance/activity-entries.ts:16`) and `InteractionPerformancePolicy`
// synthesises `away` on inactivity / `neutral` on scene changes.
//
// This file exists so a future "let's make the LLM vary attention" change has to
// confront what the field means before touching it.
import assert from 'node:assert/strict'
import test from 'node:test'

import { AttentionController } from './performance/AttentionController.ts'

const settle = (controller: AttentionController, seconds: number) => {
  const dt = 1 / 60
  let sample = controller.update(dt)
  for (let t = 0; t < seconds; t += dt) sample = controller.update(dt)
  return sample
}

test('user and neutral are the SAME thing: weight 0, no offset (hand gaze back)', () => {
  const asUser = new AttentionController(1)
  asUser.set('user')
  const userSample = asUser.update(1 / 60)
  const asNeutral = new AttentionController(1)
  asNeutral.set('neutral')
  const neutralSample = asNeutral.update(1 / 60)
  assert.deepEqual(userSample, { values: {}, weight: 0 })
  assert.deepEqual(userSample, neutralSample, 'user/neutral must be indistinguishable')
})

test('only away and screen own attention', () => {
  for (const [target, owns] of [['away', true], ['screen', true], ['user', false], ['neutral', false]] as const) {
    const controller = new AttentionController(1)
    controller.set(target as 'away' | 'screen' | 'user' | 'neutral')
    const sample = settle(controller, 2)
    if (owns) {
      assert.ok(sample.weight > 0.5, `${target} must own attention, got weight ${sample.weight}`)
    } else {
      assert.equal(sample.weight, 0, `${target} must release attention`)
      assert.deepEqual(sample.values, {})
    }
  }
})

test('away is a bounded glance whose direction alternates on each entry', () => {
  const controller = new AttentionController(1)
  controller.set('away', 2400)
  const first = settle(controller, 1)
  assert.equal(Math.abs(first.values['head.x'] ?? 0), 4.2, 'away head offset is 4.2deg')
  assert.equal(Math.abs(first.values['eye.x'] ?? 0), 0.3)

  // Leaving away and re-entering flips the side (so repeated thinking glances do
  // not always look the same way).
  controller.set('user')
  settle(controller, 2)
  controller.set('away', 2400)
  const second = settle(controller, 1)
  assert.equal(
    Math.sign(second.values['head.x'] ?? 0),
    -Math.sign(first.values['head.x'] ?? 0),
    're-entering away must mirror the glance',
  )
})

test('screen ownership is centered by design', () => {
  const controller = new AttentionController(1)
  controller.set('screen')
  const sample = settle(controller, 2)
  assert.ok(sample.weight > 0.5, 'screen must own attention')
  assert.deepEqual(sample.values, { 'eye.x': 0, 'eye.y': 0, 'head.x': 0, 'head.y': 0 })
})

test('expiry releases attention and glides out instead of snapping', () => {
  const controller = new AttentionController(1)
  controller.set('away', 600)
  const held = settle(controller, 0.5)
  assert.ok(held.weight > 0, 'away must be active before expiry')

  // After the timer expires the offset must still be held while the weight fades
  // (zeroing it in one frame was the "thinking 态闪现回正" regression).
  const dt = 1 / 60
  let maxStep = 0
  let previous = held.values['head.x'] ?? 0
  for (let frame = 0; frame < Math.round(1.5 / dt); frame += 1) {
    const sample = controller.update(dt)
    const current = sample.values['head.x'] ?? 0
    maxStep = Math.max(maxStep, Math.abs(current - previous))
    previous = current
  }
  assert.ok(maxStep < 1.0, `head.x jumped ${maxStep.toFixed(2)}deg in one frame after expiry`)
})
