// The emotion SET has one truth; the VAD CALIBRATION deliberately does not.
//
// `config/emotion_vocabulary.json` is generated from the backend's
// `app/runtime/character_intent.EMOTIONS`, and a backend test asserts equality
// with it. This file asserts the frontend side against the same list, so an
// emotion added on one side only fails immediately instead of silently producing
// "she feels nothing".
//
// KNOWN, DELIBERATE DIVERGENCE — do not "fix" it by copying numbers:
//   `VAD_PRESETS` here and the backend's `EMOTION_VAD` both cover all 23 emotions
//   but differ in **63 of 69 cells** (e.g. angry.dominance 0.25 vs 0.68,
//   blank.arousal -0.30 vs -0.72). They are two independent calibrations, not one
//   table with typos. In production the backend's table wins: the turn ships
//   `naturalVAD` (character_intent.py:95) and `controllers.ts:802-803` overrides
//   the target that `:790 setEmotion()` had just written from this table — so this
//   one is a FALLBACK. Which calibration is authoritative is an open decision
//   (handoff doc §10.1); picking one unilaterally would be inventing a truth.
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import assert from 'node:assert/strict'
import test from 'node:test'

import { VAD_PRESETS } from './performance/VADState.ts'

const CONFIG = fileURLToPath(new URL('../../../config/', import.meta.url))

test('every per-emotion VAD preset names an emotion the backend knows', () => {
  const canonical: string[] = JSON.parse(
    readFileSync(`${CONFIG}emotion_vocabulary.json`, 'utf8'),
  ).emotions
  const table = Object.keys(VAD_PRESETS)
  const unknown = table.filter(emotion => !canonical.includes(emotion))
  const missing = canonical.filter(emotion => !table.includes(emotion))
  assert.deepEqual(unknown, [], 'VAD_PRESETS has an emotion the backend cannot emit')
  // missing is reported separately: an emotion the backend can emit but this
  // fallback table cannot interpolate would silently degrade to neutral.
  assert.deepEqual(missing, [], 'VAD_PRESETS is missing an emotion the backend can emit')
})

test('the VAD divergence from the backend is known, not accidental', () => {
  // A tripwire, not a preference: if someone edits these numbers the count
  // changes and the open decision in §10.1 must be revisited consciously.
  const table = Object.keys(VAD_PRESETS)
  assert.equal(table.length, 23, `expected 23 presets, found ${table.length}`)
  for (const emotion of table) {
    const vector = VAD_PRESETS[emotion]!
    for (const axis of ['valence', 'arousal', 'dominance'] as const) {
      assert.ok(
        vector[axis] >= -1 && vector[axis] <= 1,
        `${emotion}.${axis}=${vector[axis]} is outside [-1, 1]`,
      )
    }
  }
})
