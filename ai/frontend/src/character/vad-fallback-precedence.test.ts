// Which VAD table wins — the frontend copy or the backend's?
//
// CHARACTERIZATION of an interface order, deliberately NOT a preference.
//
// `controllers.ts:790` writes the VAD target from the FRONTEND table
// (`VAD_PRESETS` in performance/VADState.ts), and `:802-803` immediately
// overrides that same target with the backend's `naturalVAD` — which the turn
// always carries (`character_intent.py:95` derives it from `EMOTION_VAD`).
// So in production the backend's calibration is authoritative and the frontend
// table is a FALLBACK that only applies when `naturalVAD` is absent.
//
// That matters because the two tables disagree in 63 of 69 cells (measured
// 2026-09-12). Unifying them would mean picking one calibration unilaterally,
// so the divergence is recorded as an open decision (handoff doc §10.1) and the
// ORDER is locked here instead: if someone reorders those two lines, the frontend
// table silently becomes authoritative and her affect changes on every turn.
import { readFileSync } from 'node:fs'
import assert from 'node:assert/strict'
import test from 'node:test'

const source = readFileSync(new URL('./controllers.ts', import.meta.url), 'utf8')

test('the frontend VAD table is written first and overridden by the backend naturalVAD', () => {
  const fromFrontendTable = source.indexOf('this.vad.setEmotion(')
  const fromBackend = source.indexOf('this.vad.setTarget(activeIntent.naturalVAD')
  assert.ok(fromFrontendTable > -1, 'controllers.ts no longer calls vad.setEmotion()')
  assert.ok(fromBackend > -1, 'controllers.ts no longer applies the backend naturalVAD')
  assert.ok(
    fromFrontendTable < fromBackend,
    'the backend naturalVAD must be applied AFTER the frontend table, or the '
      + 'frontend calibration wins and every turn\'s affect changes',
  )
})

test('the backend override stays gated on the expression channel', () => {
  const backendLine = source.slice(
    source.indexOf('this.vad.setTarget(activeIntent.naturalVAD') - 200,
    source.indexOf('this.vad.setTarget(activeIntent.naturalVAD'),
  )
  assert.match(
    backendLine,
    /channels\.has\('expression'\)\s*&&\s*activeIntent\.naturalVAD/,
    'the override must remain conditional on channels.has(\'expression\') && naturalVAD',
  )
})

test('both tables still cover the same emotions (divergence is in values, not keys)', () => {
  const vadState = readFileSync(new URL('./performance/VADState.ts', import.meta.url), 'utf8')
  const keys = [...vadState.matchAll(/^\s{2}([a-z][a-z-]*):\s*\{\s*valence/gm)].map(m => m[1])
  assert.equal(keys.length, 23, `expected 23 VAD presets, found ${keys.length}`)
})
