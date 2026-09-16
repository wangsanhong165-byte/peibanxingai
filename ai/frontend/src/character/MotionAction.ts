import type { MotionKeyframe, MotionPreset } from './MotionArbiter'
import type { AvatarLogicalMotionPreset } from './AvatarCapabilityProfile.ts'
import { sampleMotionCurve } from './performance/MotionCurve.ts'

export const MOTION_PRIMITIVES = [
  'nod',
  'tilt_left',
  'tilt_right',
  'lean_forward',
  'lean_back',
  'sway',
  'look_left',
  'look_right',
  'breathe',
  'shrug',
  // 2026-09-05 narrative tokens (口是心非 leak body language):
  'peek',
] as const

export type MotionPrimitive = typeof MOTION_PRIMITIVES[number]

export interface MotionActionStep {
  atMs: number
  durationMs: number
  primitive: MotionPrimitive
  intensity: number
}

export interface MotionPlan {
  durationMs: number
  steps: MotionActionStep[]
}

export interface MotionActionDefinition extends MotionPlan {
  version: 1
  id: string
  name: string
  recoveryMs?: number
}

export type Live2DActionsByModel = Record<string, MotionActionDefinition[]>

export interface MotionPlanValidation {
  ok: boolean
  errors: string[]
  plan?: MotionPlan
}

type PrimitiveFrame = {
  progress: number
  values: Record<string, number>
}

// LLM plans are still capped to 8s by the backend boundary. Locally generated
// speech choreography may span a longer decoded utterance.
const MAX_ACTION_DURATION_MS = 30_000
const MAX_LLM_STEPS = 3
const MAX_AUTHORED_STEPS = 16
const MAX_LOGICAL_PRESETS = 32
const MAX_LOGICAL_KEYFRAMES = 256
const SAFE_LOGICAL_PARAMETER = /^(head|body|eye|brow|mouth|blink|tail|arm|hand|ear|hair|accessory)\.[a-z][a-z0-9]*(?:\.[a-z][a-z0-9]*)*$/

export function validateMotionPlan(
  value: unknown,
  maxSteps = MAX_LLM_STEPS,
): MotionPlanValidation {
  const errors: string[] = []
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    return { ok: false, errors: ['motion plan must be an object'] }
  }
  const record = value as Record<string, unknown>
  if ('keyframes' in record || 'parameter' in record || 'parameters' in record) {
    errors.push('renderer parameters and keyframes are not allowed in a motion plan')
  }
  const durationMs = finiteNumber(record.durationMs)
  if (durationMs === null || durationMs < 300 || durationMs > MAX_ACTION_DURATION_MS) {
    errors.push(`durationMs must be between 300 and ${MAX_ACTION_DURATION_MS}`)
  }
  if (!Array.isArray(record.steps) || record.steps.length < 1 || record.steps.length > maxSteps) {
    errors.push(`steps must contain between 1 and ${maxSteps} entries`)
  }

  const steps: MotionActionStep[] = []
  if (Array.isArray(record.steps)) {
    record.steps.slice(0, maxSteps + 1).forEach((raw, index) => {
      if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
        errors.push(`steps[${index}] must be an object`)
        return
      }
      const step = raw as Record<string, unknown>
      if ('parameter' in step || 'value' in step || 'keyframes' in step) {
        errors.push(`steps[${index}] cannot contain renderer parameters or keyframes`)
      }
      const primitive = typeof step.primitive === 'string' ? step.primitive : ''
      if (!MOTION_PRIMITIVES.includes(primitive as MotionPrimitive)) {
        errors.push(`steps[${index}].primitive is not allowed`)
      }
      const atMs = finiteNumber(step.atMs)
      const stepDuration = finiteNumber(step.durationMs)
      const intensity = finiteNumber(step.intensity)
      if (atMs === null || atMs < 0 || (durationMs !== null && atMs > durationMs)) {
        errors.push(`steps[${index}].atMs is outside the action duration`)
      }
      if (stepDuration === null || stepDuration < 120 || stepDuration > 2_500) {
        errors.push(`steps[${index}].durationMs must be between 120 and 2500`)
      }
      if (
        atMs !== null
        && stepDuration !== null
        && durationMs !== null
        && atMs + stepDuration > durationMs
      ) {
        errors.push(`steps[${index}] ends after the action duration`)
      }
      if (intensity === null || intensity < 0 || intensity > 1) {
        errors.push(`steps[${index}].intensity must be between 0 and 1`)
      }
      if (
        MOTION_PRIMITIVES.includes(primitive as MotionPrimitive)
        && atMs !== null
        && stepDuration !== null
        && intensity !== null
      ) {
        steps.push({
          atMs: Math.round(atMs),
          durationMs: Math.round(stepDuration),
          primitive: primitive as MotionPrimitive,
          intensity,
        })
      }
    })
  }

  return {
    ok: errors.length === 0,
    errors,
    plan: errors.length === 0 && durationMs !== null
      ? { durationMs: Math.round(durationMs), steps }
      : undefined,
  }
}

export function normalizeMotionAction(value: unknown): MotionActionDefinition {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new Error('Action must be an object')
  }
  const record = value as Record<string, unknown>
  const validation = validateMotionPlan(record, MAX_AUTHORED_STEPS)
  if (!validation.ok || !validation.plan) {
    throw new Error(validation.errors.join('; '))
  }
  const id = normalizeActionId(record.id)
  const name = typeof record.name === 'string' && record.name.trim()
    ? record.name.trim().slice(0, 48)
    : id
  const recoveryMs = finiteNumber(record.recoveryMs)
  return {
    version: 1,
    id,
    name,
    durationMs: validation.plan.durationMs,
    steps: validation.plan.steps,
    ...(recoveryMs !== null
      ? { recoveryMs: Math.round(clamp(recoveryMs, 300, 600)) }
      : {}),
  }
}

export function normalizeMotionActions(value: unknown): MotionActionDefinition[] {
  if (!Array.isArray(value)) return []
  const actions: MotionActionDefinition[] = []
  const ids = new Set<string>()
  for (const raw of value.slice(0, 32)) {
    try {
      const action = normalizeMotionAction(raw)
      if (ids.has(action.id)) continue
      ids.add(action.id)
      actions.push(action)
    } catch {
      // Invalid persisted/imported actions are omitted rather than entering runtime.
    }
  }
  return actions
}

/**
 * Normalize trusted model-authored timelines. These are intentionally a
 * different boundary from LLM motion plans: they may contain many logical
 * keyframes, but never renderer IDs such as ParamAngleX.
 */
export function normalizeLogicalMotionPresets(value: unknown): AvatarLogicalMotionPreset[] {
  if (!Array.isArray(value)) return []
  const presets: AvatarLogicalMotionPreset[] = []
  const names = new Set<string>()
  for (const raw of value.slice(0, MAX_LOGICAL_PRESETS)) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) continue
    const record = raw as Record<string, unknown>
    const name = normalizePresetName(record.name)
    const duration = finiteNumber(record.duration)
    const rawKeyframes = record.keyframes
    if (!name || duration === null || duration < 300 || duration > MAX_ACTION_DURATION_MS
        || !Array.isArray(rawKeyframes) || rawKeyframes.length < 2) continue
    if (names.has(name)) continue
    const keyframes: AvatarLogicalMotionPreset['keyframes'] = []
    for (const rawFrame of rawKeyframes.slice(0, MAX_LOGICAL_KEYFRAMES)) {
      if (!rawFrame || typeof rawFrame !== 'object' || Array.isArray(rawFrame)) continue
      const frame = rawFrame as Record<string, unknown>
      const time = finiteNumber(frame.time)
      const parameter = typeof frame.parameter === 'string' ? frame.parameter.trim().toLowerCase() : ''
      const value = finiteNumber(frame.value)
      if (time === null || value === null || !SAFE_LOGICAL_PARAMETER.test(parameter)) continue
      if (time < 0 || time > duration || value < -30 || value > 30) continue
      keyframes.push({ time: Math.round(time), parameter, value })
    }
    if (keyframes.length < 2) continue
    keyframes.sort((left, right) => left.time - right.time || left.parameter.localeCompare(right.parameter))
    names.add(name)
    const fadeInMs = finiteNumber(record.fadeInMs)
    const recoveryMs = finiteNumber(record.recoveryMs)
    presets.push({
      name,
      duration: Math.round(duration),
      keyframes,
      ...(fadeInMs !== null ? { fadeInMs: Math.round(clamp(fadeInMs, 0, 500)) } : {}),
      ...(recoveryMs !== null ? { recoveryMs: Math.round(clamp(recoveryMs, 300, 600)) } : {}),
    })
  }
  return presets
}

export function compileMotionAction(action: MotionActionDefinition): MotionPreset {
  const tracks = action.steps.map(step => ({
    start: step.atMs,
    end: step.atMs + step.durationMs,
    duration: step.durationMs,
    intensity: step.intensity,
    frames: primitiveFrames(step.primitive),
  }))
  const parameters = new Set(tracks.flatMap(track =>
    track.frames.flatMap(frame => Object.keys(frame.values))))
  const timeline = new Set<number>([0, action.durationMs])
  for (const track of tracks) {
    for (const frame of track.frames) {
      timeline.add(Math.round(clamp(
        track.start + track.duration * frame.progress,
        0,
        action.durationMs,
      )))
    }
  }
  const keyframes: MotionKeyframe[] = []
  for (const time of [...timeline].sort((left, right) => left - right)) {
    for (const parameter of parameters) {
      let value = 0
      for (const track of tracks) {
        if (time < track.start || time > track.end) continue
        const localProgress = clamp((time - track.start) / track.duration, 0, 1)
        const frames = track.frames
          .filter(frame => parameter in frame.values)
          .map(frame => ({ time: frame.progress, value: frame.values[parameter] }))
        if (frames.length) value += sampleMotionCurve(frames, localProgress) * track.intensity
      }
      keyframes.push({ time, parameter, value })
    }
  }
  return {
    name: action.id,
    duration: action.durationMs,
    recoveryMs: action.recoveryMs ?? 420,
    keyframes,
  }
}

export function compileMotionPlan(
  plan: unknown,
  id: string,
  name = 'AI 动作',
): MotionPreset | null {
  const validation = validateMotionPlan(plan)
  if (!validation.ok || !validation.plan) return null
  const action: MotionActionDefinition = {
    version: 1,
    id: normalizeActionId(id),
    name,
    ...validation.plan,
  }
  return compileMotionAction(action)
}

/** Compile semantic gestures through a restrained model-specific recipe. */
export function compileMotionPlanForModel(
  plan: unknown,
  id: string,
  modelName: string,
  name = 'AI 动作',
): MotionPreset | null {
  const preset = compileMotionPlan(plan, id, name)
  if (!preset) return null
  const normalizedModel = modelName.toLowerCase()
  if (!['design_genius_white', 'shirone'].includes(normalizedModel)) return preset

  const frames = preset.keyframes.map(frame => ({ ...frame }))
  const occupied = new Set(frames.map(frame => `${frame.time}:${frame.parameter}`))
  const couplings: Record<string, { parameter: string; scale: number }> = {
    'head.x': { parameter: 'body.x', scale: normalizedModel === 'shirone' ? -0.14 : -0.1 },
    'head.y': { parameter: 'body.y', scale: normalizedModel === 'shirone' ? -0.2 : -0.16 },
    'head.z': { parameter: 'body.z', scale: normalizedModel === 'shirone' ? -0.24 : -0.18 },
  }
  if (normalizedModel === 'shirone') {
    for (const frame of preset.keyframes) {
      if (!['body.x', 'body.y', 'body.z', 'head.z'].includes(frame.parameter)) continue
      const key = `${frame.time}:tail.z`
      if (occupied.has(key)) continue
      occupied.add(key)
      frames.push({
        time: frame.time,
        parameter: 'tail.z',
        value: frame.value * (frame.parameter === 'head.z' ? -0.22 : 0.16),
      })
    }
  }
  for (const frame of preset.keyframes) {
    const coupling = couplings[frame.parameter]
    if (!coupling) continue
    const key = `${frame.time}:${coupling.parameter}`
    if (occupied.has(key)) continue
    occupied.add(key)
    frames.push({
      time: frame.time,
      parameter: coupling.parameter,
      value: frame.value * coupling.scale,
    })
  }
  frames.sort((left, right) => left.time - right.time
    || left.parameter.localeCompare(right.parameter))
  return { ...preset, keyframes: frames }
}

function primitiveFrames(primitive: MotionPrimitive): PrimitiveFrame[] {
  // 2026-09-05 dynamics classes: the old single profile (fast attack +
  // overshoot) is right for LIGHT head beats and wrong for MASS moves — a
  // torso lean with a head-beat attack reads eerie when slow and twitchy
  // when fast (user report). Three archetypes:
  //   snappy  — light head/eye accents: fast attack, 12% overshoot, settle
  //   weighted— torso mass moves: anticipation (~8% reverse), slow-in to a
  //             .5 peak, long settle; secondary axes (head/gaze) absent from
  //             early frames stay 0 and therefore LAG the torso for free
  //   fluid   — gaze/glides: no attack, no overshoot, eyes lead
  // Peaks keep the Phase-A calibration amplitudes (docs/live2d-tuning-plan.md).
  switch (primitive) {
    case 'nod':
      // 2026-09-08 ear accent: ears perk forward on the downbeat (agreeing
      // ears) — ear.front/back is a calibrated-VISIBLE channel (ear.z swing
      // reads at ±1), body is not.
      return [
        { progress: 0, values: { 'head.y': 0 } },
        // 2026-09-15: ears lead the head by one frame (a cat's ears answer
        // before the chin does) and carry ~0.45 of their ±1 range.
        { progress: .08, values: { 'head.y': -5, 'head.z': 1.1, 'ear.left.forward': .6, 'ear.right.forward': .6 } },
        { progress: .36, values: { 'head.y': -10, 'ear.left.forward': .68, 'ear.right.forward': .68 } },
        { progress: .72, values: { 'head.y': 5, 'ear.left.forward': .15, 'ear.right.forward': .15 } },
        { progress: 1, values: { 'head.y': 0 } },
      ]
    case 'tilt_left':
      // 2026-09-07: a sassy tilt commits slower than a nod (the head travels
      // with attitude, not alarm) — the .10 snappy attack read as whip-fast
      // at 12deg (user report: 快速歪头). Weighted attack + soft overshoot.
      // 2026-09-08 ear accent: the LOW-side ear folds back, the high side
      // perks — head-tilt ear language.
      // 2026-09-16 (measured in pixels, not parameters): the fold was 2.1x the
      // perk, so the two ears travelled very different distances across a turn
      // (pixel motion per head-motion: left 0.59 vs right 0.75) and read as
      // inconsistent rather than as one gesture. Now 1.3:1 — the language is
      // unchanged, the imbalance is gone.
      // 2026-09-15: a small same-side tail flick. The tail is a lever, so it
      // answers a committed head tilt without needing much travel.
      return [
        { progress: 0, values: { 'head.z': 0, 'tail.z': 0 } },
        { progress: .18, values: { 'head.z': -7, 'head.x': -2.2, 'ear.left.forward': -.68, 'ear.right.forward': .52, 'tail.z': -2 } },
        { progress: .5, values: { 'head.z': -13.5, 'head.x': -3.4, 'ear.left.forward': -.76, 'ear.right.forward': .58, 'tail.z': -3.2 } },
        { progress: .8, values: { 'head.z': -11, 'head.x': -2.6, 'ear.left.forward': -.5, 'ear.right.forward': .38, 'tail.z': -2 } },
        { progress: 1, values: { 'head.z': 0, 'tail.z': 0 } },
      ]
    case 'tilt_right':
      return [
        { progress: 0, values: { 'head.z': 0, 'tail.z': 0 } },
        { progress: .18, values: { 'head.z': 7, 'head.x': 2.2, 'ear.right.forward': -.68, 'ear.left.forward': .52, 'tail.z': 2 } },
        { progress: .5, values: { 'head.z': 13.5, 'head.x': 3.4, 'ear.right.forward': -.76, 'ear.left.forward': .58, 'tail.z': 3.2 } },
        { progress: .8, values: { 'head.z': 11, 'head.x': 2.6, 'ear.right.forward': -.5, 'ear.left.forward': .38, 'tail.z': 2 } },
        { progress: 1, values: { 'head.z': 0, 'tail.z': 0 } },
      ]
    case 'lean_forward':
      // 2026-09-07 budget re-allocation: body.y pitch is a visually dead
      // channel on shirone (user slider test, max = imperceptible) — the
      // lean-in reads through HEAD pitch with a small torso residual.
      // 2026-09-08: ears fold back on the approach (shy lean-in language).
      // 2026-09-15: head pitch 4.5 -> 5.5 (the lean was only reaching 24% of
      // the calibrated band) and the tail lifts a little on the approach.
      return weightedFrames({
        'head.y': 5.5, 'head.z': 1.4, 'body.y': 1.5, 'tail.z': 2.4,
        'ear.left.forward': -.55, 'ear.right.forward': -.55,
      })
    case 'lean_back':
      return weightedFrames({ 'head.y': -3.5, 'head.z': -1.2, 'body.y': -1, 'tail.z': -1.8 })
    case 'sway':
      // 2026-09-08 calibration rewire: body.x is a visually DEAD channel
      // (±10 full swing diffs below idle jitter), so the weight shift reads
      // through head.z tilt with a token torso residual and a counter-gaze —
      // the eyes stay with the viewer while the weight travels.
      // 2026-09-15: the TAIL carries the weight shift too. It is the strongest
      // channel on this model (root calibrated across ±45) and the last visible
      // trace of the torso, so a weight shift that never reaches it reads as a
      // floating head. Measured before this change: the tail root travelled
      // 0.83 of its 90-unit band during real speech — 0.9%, i.e. frozen.
      return [
        { progress: 0, values: { 'body.x': 0, 'head.z': 0, 'eye.x': 0, 'tail.z': 0 } },
        { progress: .16, values: { 'body.x': -2.2, 'head.z': -5.4, 'eye.x': .15, 'tail.z': -6 } },
        { progress: .45, values: { 'body.x': -2.4, 'head.z': -5.8, 'eye.x': .18, 'tail.z': -6.5 } },
        { progress: .78, values: { 'body.x': 2, 'head.z': 4.9, 'eye.x': -.14, 'tail.z': 5 } },
        { progress: 1, values: { 'body.x': 0, 'head.z': 0, 'eye.x': 0, 'tail.z': 0 } },
      ]
    case 'look_left':
      return fluidLookFrames(-1)
    case 'look_right':
      return fluidLookFrames(1)
    case 'breathe':
      // body.y dead channel — the breath beat rides the head instead.
      // 2026-09-15: 2 -> 3.2 head pitch and a small ear settle. At 2 the beat
      // was 11% of the calibrated band, i.e. it occupied a beat slot in six
      // emotion tables and showed nothing.
      return fluidFrames({
        'head.y': 3.2,
        'ear.left.forward': -.2, 'ear.right.forward': -.2,
      })
    case 'shrug':
      // 2026-09-08: the readable shrug on shirone is the head.z
      // shoulder-illusion + a small head tuck; body.y stays a token residual
      // (dead channel). Ears flick up — the questioning accent the static
      // skeleton can't show through actual shoulders.
      return combinedFrames({
        'head.z': 4, 'head.y': -1.4, 'body.y': .8,
        'ear.left.forward': .6, 'ear.right.forward': .6,
      })
    case 'peek': {
      // 口是心非泄露帧: eyes dart back toward the user while the head stays
      // mostly turned away — the "trying not to care but looking" beat.
      // direction: +side = eyes return toward front from a turn-away.
      // (unblock 2026-09-05: `side` was referenced but never defined; the
      // arbiter's mirror alternation flips sides across plays.)
      // 2026-09-08 ear accent: the ear on the peek side rotates toward the
      // user, the far ear flattens — caught-looking ear language.
      const side = 1
      return [
        { progress: 0, values: { 'eye.x': 0, 'head.x': 0 } },
        { progress: .18, values: { 'eye.x': side * .7, 'head.x': side * 2, 'ear.right.forward': .5, 'ear.left.forward': -.18 } },
        { progress: .55, values: { 'eye.x': side * .5, 'head.x': side * 3.5, 'ear.right.forward': .55, 'ear.left.forward': -.22 } },
        { progress: .85, values: { 'eye.x': side * .12, 'head.x': side * .8, 'ear.right.forward': .15 } },
        { progress: 1, values: { 'eye.x': 0, 'head.x': 0 } },
      ]
    }
  }
}

function combinedFrames(values: Record<string, number>): PrimitiveFrame[] {
  const zero = Object.fromEntries(Object.keys(values).map(key => [key, 0]))
  const overshoot = Object.fromEntries(
    Object.keys(values).map(key => [key, values[key] * 1.12]),
  )
  const settle = Object.fromEntries(
    Object.keys(values).map(key => [key, values[key] * -0.08]),
  )
  return [
    { progress: 0, values: zero },
    { progress: .10, values },
    { progress: .40, values: overshoot },
    { progress: .85, values: settle },
    { progress: 1, values: zero },
  ]
}

function weightedFrames(values: Record<string, number>): PrimitiveFrame[] {
  // Only the PRIMARY axis (first key) participates in anticipation — the
  // secondary axes (head/gaze) are absent from the early frames, and the
  // compiler treats missing as 0, so they LAG the torso for free.
  const primary = Object.keys(values)[0]
  const zero = Object.fromEntries(Object.keys(values).map(key => [key, 0]))
  const anticipation = { [primary]: values[primary] * -0.08 }
  const hold = Object.fromEntries(
    Object.keys(values).map(key => [key, values[key] * 0.9]),
  )
  // Mass move: tiny counter-move first (anticipation), slow-in to the .5
  // peak, long weighted settle.
  return [
    { progress: 0, values: zero },
    { progress: .07, values: anticipation },
    { progress: .5, values },
    { progress: .8, values: hold },
    { progress: 1, values: zero },
  ]
}

function fluidFrames(values: Record<string, number>): PrimitiveFrame[] {
  const zero = Object.fromEntries(Object.keys(values).map(key => [key, 0]))
  const glide = Object.fromEntries(
    Object.keys(values).map(key => [key, values[key] * 0.94]),
  )
  return [
    { progress: 0, values: zero },
    { progress: .3, values },
    { progress: .75, values: glide },
    { progress: 1, values: zero },
  ]
}

function fluidLookFrames(side: -1 | 1): PrimitiveFrame[] {
  // Eyes lead the glance, head follows late, then both ease back — a look
  // is never one rigid axis.
  // 2026-09-15: 7 -> 8 (a glance was reaching only 31% of the ±20 band, which
  // is the difference between "noticing something" and "barely moving").
  // 2026-09-16 whole-body: a glance is a 3-D head move, not a bare yaw — the
  // head tilts slightly toward the same side and the tail answers the turn.
  // Measured before: head.x against head.z was -0.20 and against the tail 0.02
  // on the real app, because look_* moved head.x alone while tilt_* moved
  // head.z and the tail — the neck and the tail had no common cause.
  return [
    { progress: 0, values: { 'eye.x': 0, 'head.x': 0, 'head.z': 0, 'tail.z': 0 } },
    { progress: .14, values: { 'eye.x': side * .75, 'head.x': 0, 'head.z': 0, 'tail.z': 0 } },
    { progress: .5, values: { 'eye.x': side * .6, 'head.x': side * 8, 'head.z': side * 3, 'tail.z': side * 2.4 } },
    { progress: .85, values: { 'eye.x': side * .18, 'head.x': side * 6, 'head.z': side * 2.2, 'tail.z': side * 1.7 } },
    { progress: 1, values: { 'eye.x': 0, 'head.x': 0, 'head.z': 0, 'tail.z': 0 } },
  ]
}

function normalizeActionId(value: unknown): string {
  const raw = typeof value === 'string' ? value.trim().toLowerCase() : ''
  const normalized = raw.replace(/[^a-z0-9_-]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 40)
  if (!normalized) throw new Error('Action id is required')
  return normalized
}

function normalizePresetName(value: unknown): string {
  const raw = typeof value === 'string' ? value.trim().toLowerCase() : ''
  return raw.replace(/[^a-z0-9_-]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 48)
}

function finiteNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value))
}
