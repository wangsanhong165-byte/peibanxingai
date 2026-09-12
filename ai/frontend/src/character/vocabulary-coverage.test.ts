// Cross-layer vocabulary coverage lock for the performance side.
//
// WHY: the emotion vocabulary is declared in several places (backend
// `EMOTIONS`, per-model `prompt_emotions` + `emotion_map` in
// config/live2d_models.json, per-model `expressionMap` in
// config/avatar_profiles/*.json, and these TS tables). Nothing asserted that a
// model offering an emotion can actually render it, so a new `prompt_emotions`
// entry — or a renamed table key — could silently produce an emotion with no
// face, no stance, no beats and no idle tint: visible as "she feels nothing"
// with no error anywhere. Measured 2026-09-11 across all 6 shipped models.
//
// Face resolution is a MERGE (`controllers.ts:346-347`):
//     { ...server emotionMap, ...profile expressionMap }
// where the profile wins on conflicts. The profile map is therefore an OVERRIDE,
// not the full palette — Design_genius_White ships an empty profile map and is
// still fully covered by the server map. Anything asserting on the profile
// alone reports phantom gaps.
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import assert from 'node:assert/strict'
import test from 'node:test'

import { POSTURE_SETS, emotionBeats, IDLE_TINTS } from './performance/performance-recipes.ts'

const CONFIG = fileURLToPath(new URL('../../../config/', import.meta.url))

const models: Record<string, any> = JSON.parse(
  readFileSync(join(CONFIG, 'live2d_models.json'), 'utf8'),
)
const profiles = new Map<string, any>(
  readdirSync(join(CONFIG, 'avatar_profiles'))
    .filter(name => name.endsWith('.json'))
    .map(name => [
      name.replace(/\.json$/, ''),
      JSON.parse(readFileSync(join(CONFIG, 'avatar_profiles', name), 'utf8')),
    ]),
)

/** The palette a model can actually render, using production's merge order. */
function mergedFaceMap(model: string): Record<string, string> {
  const server = models[model]?.emotion_map ?? {}
  const profile = profiles.get(model)?.expressionMap ?? {}
  return { ...server, ...profile }
}

function promptEmotions(model: string): string[] {
  return (models[model]?.prompt_emotions ?? []).map((value: unknown) => String(value).toLowerCase())
}

// `neutral` is deliberately absent from the posture/idle-tint tables — it is the
// resting state and performance-recipes.ts documents that calm/neutral must read
// apart via the body, so neutral simply has no stance or tint.
const INTENTIONALLY_UNSTYLED = ['neutral'] as const

// Gaps that exist TODAY and are deliberately not fixed in this change: authoring
// new body language alters how she looks and needs an A/B against the scenario
// baselines (docs/performance-recipes-sop.md §3). Recording them here is the
// point — a NEW gap must fail this test instead of shipping silently.
const DECLARED_GAPS: Record<string, readonly string[]> = {
  posture: ['blank', 'dizzy'],
  beats: ['blank', 'smile', 'laughing', 'dizzy'],
  idleTint: ['blank', 'smile', 'dizzy'],
}

function missing(offered: string[], covered: readonly string[], allowed: readonly string[]): string[] {
  const cover = new Set([...covered, ...allowed])
  return offered.filter(emotion => !cover.has(emotion))
}

test('every model can render a face for every emotion it offers', () => {
  const failures: string[] = []
  for (const model of Object.keys(models)) {
    const face = mergedFaceMap(model)
    if (!Object.keys(face).length) continue // no face layer at all (e.g. asset-only preset)
    const gaps = missing(promptEmotions(model), Object.keys(face), [])
    if (gaps.length) failures.push(`${model}: no face for ${gaps.join(', ')}`)
  }
  assert.deepEqual(failures, [], 'a model offers emotions it cannot render')
})

test('posture / beats / idle-tint coverage only shrinks, never grows', () => {
  // Probes MUST return a boolean: `Array.prototype.filter` keeps every element
  // whose predicate is truthy, and `[]` is truthy — returning the array itself
  // made these two rows vacuously green (caught by injecting a gap and watching
  // the test stay green when it had to go red).
  const tables: Record<string, (emotion: string) => boolean> = {
    posture: emotion => Boolean(POSTURE_SETS.lively[emotion]),
    beats: emotion => Boolean(emotionBeats(emotion)),
    idleTint: emotion => Boolean(IDLE_TINTS[emotion]),
  }
  const failures: string[] = []
  for (const model of Object.keys(models)) {
    const offered = promptEmotions(model)
    for (const [table, probe] of Object.entries(tables)) {
      const allowed = table === 'posture' || table === 'idleTint' ? INTENTIONALLY_UNSTYLED : []
      const gaps = missing(offered, offered.filter(probe), allowed)
      const undeclared = gaps.filter(emotion => !DECLARED_GAPS[table]?.includes(emotion))
      if (undeclared.length) {
        failures.push(`${model} / ${table}: undeclared gap ${undeclared.join(', ')}`)
      }
    }
  }
  assert.deepEqual(failures, [], 'new body-language gap appeared (or an old one was silently widened)')
})

test('declared gaps are still real (delete them as they get authored)', () => {
  const stillMissing: string[] = []
  for (const model of Object.keys(models)) {
    const offered = promptEmotions(model)
    if (missing(offered, offered.filter(e => Boolean(emotionBeats(e))), []).includes('blank')) {
      stillMissing.push(`${model}:beats:blank`)
    }
  }
  assert.ok(
    stillMissing.length > 0,
    'DECLARED_GAPS no longer matches reality — the missing beats were authored, please shrink the list',
  )
})
