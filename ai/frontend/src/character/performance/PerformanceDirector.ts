import type { CharacterIntent } from '../CharacterBehaviorResolver.ts'
import type { MotionPrimitive } from '../MotionAction.ts'
import { BEHAVIOR_BEATS, emotionBeats, MIRROR_BEAT } from './performance-recipes.ts'

/** Same-emotion beats within this window must not reuse the last rotation
 *  start (2026-09-08 variety rewire A). Beyond it the hash rules alone. */
const ROTATION_MEMORY_MS = 240_000

/** Domain of `intensity*0.55 + energy*0.4` across real turns — median 0.475,
 *  p25 0.408, p90 ~0.60, max 0.78 (210 segments measured 2026-09-15). The
 *  remap below maps this observed domain onto the calibrated visible band. */
const INPUT_LOW = 0.30
const INPUT_HIGH = 0.80
/** Calibrated visible band for a co-speech beat: at 0.62 a 13.5deg tilt plays
 *  as 11.7deg, at 0.92 as 17.4deg, against the authored peak of 13.5deg. Both
 *  limits are unchanged from the 2026-09-08 tuning — no new amplitude levels. */
const VISIBLE_FLOOR = 0.62
const VISIBLE_CEIL = 0.92
/** A beat may sit this far below its OWN phrase peak. Relative rather than
 *  absolute: the shipped absolute floor also swallowed the beat-order
 *  multipliers (0.62*0.9*1.15 and 0.62*0.82*1.15 both land under it), so a
 *  softer closing beat was arithmetically impossible — the 3rd beat sat pinned
 *  at the floor on 98.1% of beats. */
const BEAT_FLOOR_RATIO = 0.72

export interface PerformanceDirectorOptions {
  audioWaitMs?: number
  repeatWindowMs?: number
  /**
   * Minimum age of the currently expressed mood before another emotion may
   * replace it. Per-segment LLM emotion labels otherwise flip the face every
   * clip (~1-2s), reading as emotional flicker; held cues keep firing their
   * beats/attention — only the expressed mood is deferred (never cancelled:
   * a mood shorter than the window is skipped, longer moods land on a later
   * cue). Neutral switches always pass. 0 disables (default: unit tests pin
   * timing semantics); production passes ~900 — deliberately close to the
   * 500ms expression fade Live2D itself defaults to, NOT multiples of it.
   */
  emotionHoldMs?: number
}

interface StagedPerformance {
  turnId: string
  base: CharacterIntent
  segments: Array<Record<string, unknown>>
  stagedAt: number
}

interface AudioTiming {
  turnId: string
  startedAt: number
  durationMs: number
}

interface ScheduledCue {
  dueAt: number
  intent: CharacterIntent
}

/**
 * Turn-scoped semantic performance scheduler.
 *
 * It adopts Soullink's duration scheduling principle: LLM semantics are
 * aligned to the real decoded audio duration, while renderer parameters and
 * per-frame curves remain owned by the existing Live2D control chain.
 */
export class PerformanceDirector {
  private readonly now: () => number
  private readonly audioWaitMs: number
  private readonly repeatWindowMs: number
  private readonly emotionHoldMs: number
  private staged: StagedPerformance | null = null
  private audio: AudioTiming | null = null
  private cues: ScheduledCue[] = []
  private emittedCueCount = 0
  private readonly recentGestures = new Map<string, number>()
  /** Per behavior|emotion rotation memory for local choreography (variety
   *  rewire A): last rotation start + when it played, so consecutive
   *  same-mood turns rotate the beat order instead of replaying it. */
  private readonly beatRotation = new Map<string, { start: number; at: number }>()
  /** Expressed-mood pacing state (see emotionHoldMs); null until a turn's first cue. */
  private lastEmotion: string | null = null
  private lastEmotionChangeAt = -Infinity

  constructor(
    now: () => number = () => performance.now(),
    options: PerformanceDirectorOptions = {},
  ) {
    this.now = now
    this.audioWaitMs = clamp(options.audioWaitMs ?? 240, 80, 800)
    this.repeatWindowMs = clamp(options.repeatWindowMs ?? 6_000, 0, 30_000)
    this.emotionHoldMs = clamp(options.emotionHoldMs ?? 0, 0, 10_000)
  }

  stage(base: CharacterIntent, segments?: Array<Record<string, unknown>>): void {
    const turnId = base.turnId || ''
    this.staged = {
      turnId,
      base: { ...base, turnId },
      segments: segments?.length ? segments.map(segment => ({ ...segment })) : [],
      stagedAt: this.now(),
    }
    this.cues = []
    this.emittedCueCount = 0
    // A new turn always opens with its own mood — never inherit the previous
    // turn's hold lock.
    this.lastEmotion = null
    this.lastEmotionChangeAt = -Infinity
    if (this.audio?.turnId === turnId) this.scheduleFromAudio(this.staged, this.audio)
  }

  onAudioStart(turnId: string, durationMs: number, sequence = 0): void {
    this.audio = {
      turnId,
      startedAt: this.now(),
      durationMs: clamp(durationMs, 120, 120_000),
    }
    if (this.staged?.turnId !== turnId) return
    // Per-segment playback (one clip per semantic segment): clip N's start IS
    // segment N's cue time — no proportional estimation needed. Re-anchor the
    // remaining cues so segment N fires now and later segments follow the real
    // measured clip lengths carried in segments[].durationMs.
    if (sequence > 0) {
      this.reanchorCuesFrom(sequence)
      return
    }
    if (this.hasMeasuredSegments()) {
      this.scheduleFromMeasuredSegments(this.staged, this.audio)
      return
    }
    this.scheduleFromAudio(this.staged, this.audio)
  }

  /** True when every staged segment carries a backend-measured durationMs. */
  private hasMeasuredSegments(): boolean {
    const segments = this.staged?.segments ?? []
    return segments.length > 0 && segments.every(
      segment => typeof segment?.durationMs === 'number' && Number.isFinite(segment.durationMs),
    )
  }

  /**
   * Real-clip timeline: cue i fires at startedAt + Σ(durationMs of clips 0..i-1).
   * Durations come from the synthesized WAVs (TTSStep), not character counts.
   */
  private scheduleFromMeasuredSegments(staged: StagedPerformance, audio: AudioTiming): void {
    const intents = this.buildIntents(staged)
    let cursor = audio.startedAt
    this.cues = intents.map((intent, index) => {
      const raw = staged.segments[index]?.durationMs
      const durationMs = clamp(typeof raw === 'number' && Number.isFinite(raw) ? raw : 1_200, 300, 30_000)
      const cue = { dueAt: cursor, intent: alignIntentToDuration(intent, durationMs) }
      cursor += durationMs
      return cue
    }).slice(this.emittedCueCount)
  }

  /**
   * Sequential playback: clip `sequence` just started, so segment `sequence`'s
   * cue is due NOW (its audio is the live clock — measured durations only pace
   * the future). Earlier segments are dropped; later ones accumulate from here.
   *
   * A cue whose segment already fired (measurement drift fired it early) must
   * NOT be regenerated: rebuilding from `sequence` alone would rewind the
   * counter and re-apply an expression/motion the previous cue already drove.
   */
  private reanchorCuesFrom(sequence: number): void {
    const staged = this.staged
    if (!staged) return
    const intents = this.buildIntents(staged)
    if (!intents.length) return
    const anchor = this.now()
    const current = clamp(Math.max(sequence, this.emittedCueCount), 0, intents.length)
    let cursor = anchor
    this.cues = intents.slice(current).map((intent, offset) => {
      const raw = staged.segments[current + offset]?.durationMs
      const durationMs = clamp(typeof raw === 'number' && Number.isFinite(raw) ? raw : 1_200, 300, 30_000)
      const cue = { dueAt: cursor, intent: alignIntentToDuration(intent, durationMs) }
      cursor += durationMs
      return cue
    })
    this.emittedCueCount = current
  }

  onAudioEnd(turnId: string): void {
    if (this.audio?.turnId === turnId) this.audio = null
    if (this.staged?.turnId === turnId) this.cues = []
  }

  /** Release a staged visual response only after playback is known unavailable. */
  onAudioUnavailable(turnId: string): void {
    if (this.staged?.turnId !== turnId || this.audio?.turnId === turnId) return
    this.scheduleFallback(this.staged)
  }

  cancelTurn(turnId: string): void {
    if (this.audio?.turnId === turnId) this.audio = null
    if (this.staged?.turnId !== turnId) return
    this.staged = null
    this.cues = []
    this.emittedCueCount = 0
    this.lastEmotion = null
    this.lastEmotionChangeAt = -Infinity
  }

  reset(): void {
    this.staged = null
    this.audio = null
    this.cues = []
    this.emittedCueCount = 0
    this.recentGestures.clear()
    this.beatRotation.clear()
    this.lastEmotion = null
    this.lastEmotionChangeAt = -Infinity
  }

  update(): CharacterIntent[] {
    const timestamp = this.now()
    const due: CharacterIntent[] = []
    while (this.cues.length && this.cues[0].dueAt <= timestamp) {
      const scheduled = this.cues.shift()!
      if (!this.staged || scheduled.intent.turnId !== this.staged.turnId) continue
      this.emittedCueCount += 1
      const accepted = this.suppressRepeatedGesture(scheduled.intent, timestamp)
      // A repeated LLM gesture may be removed, but speech must never become
      // visually silent: deterministic local choreography remains available.
      due.push(withLocalSemanticChoreography(
        this.holdEmotion(accepted, timestamp), this.beatRotation, timestamp, this.emittedCueCount))
    }
    return due
  }

  /** Mood pacing (see emotionHoldMs). The first mood of a turn always applies;
   *  a switch younger than the hold window keeps the previous mood — the cue's
   *  beats/attention still fire. The switch is DEFERRED, not cancelled: a later
   *  cue carrying it applies normally once the window has passed. Switching to
   *  `neutral` is never held — the resting face is calming, not whiplash, and
   *  a held 生气 during a quiet tail read as "stuck angry" in live testing. */
  private holdEmotion(intent: CharacterIntent, timestamp: number): CharacterIntent {
    if (this.emotionHoldMs <= 0) return intent
    const emotion = intent.emotion || 'neutral'
    if (this.lastEmotion === null) {
      this.lastEmotion = emotion
      this.lastEmotionChangeAt = timestamp
      return intent
    }
    if (emotion === this.lastEmotion) return intent
    if (emotion !== 'neutral' && timestamp - this.lastEmotionChangeAt < this.emotionHoldMs) {
      return { ...intent, emotion: this.lastEmotion }
    }
    this.lastEmotion = emotion
    this.lastEmotionChangeAt = timestamp
    return intent
  }

  getDebugState(): Record<string, unknown> {
    return {
      turnId: this.staged?.turnId ?? null,
      audio: this.audio ? { ...this.audio } : null,
      pendingCues: this.cues.map(cue => ({
        dueAt: cue.dueAt,
        emotion: cue.intent.emotion,
        behavior: cue.intent.behavior,
        hasMotionPlan: Boolean(cue.intent.motionPlan),
      })),
      emittedCueCount: this.emittedCueCount,
      recentGestureCount: this.recentGestures.size,
    }
  }

  isAwaitingAudio(turnId: string): boolean {
    return this.staged?.turnId === turnId && this.audio?.turnId !== turnId
  }

  private scheduleFallback(staged: StagedPerformance): void {
    const intents = this.buildIntents(staged)
    let dueAt = staged.stagedAt + this.audioWaitMs
    this.cues = intents.map((intent, index) => {
      const durationMs = estimateSegmentMs(staged.segments[index])
      const cue = { dueAt, intent: alignIntentToDuration(intent, durationMs) }
      if (index < intents.length - 1) dueAt += durationMs
      return cue
    })
  }

  private scheduleFromAudio(staged: StagedPerformance, audio: AudioTiming): void {
    const intents = this.buildIntents(staged)
    const weights = intents.map((_, index) => segmentWeight(staged.segments[index]))
    const totalWeight = weights.reduce((sum, value) => sum + value, 0) || 1
    let elapsedWeight = 0
    this.cues = intents.map((intent, index) => {
      const dueAt = audio.startedAt + audio.durationMs * elapsedWeight / totalWeight
      const durationMs = Math.max(300, Math.round(audio.durationMs * weights[index] / totalWeight))
      elapsedWeight += weights[index]
      return { dueAt, intent: alignIntentToDuration(intent, durationMs) }
    }).slice(this.emittedCueCount)
  }

  private buildIntents(staged: StagedPerformance): CharacterIntent[] {
    if (!staged.segments.length) return [{ ...staged.base }]
    // Sequential inheritance: a segment without an explicit emotion continues
    // the previous segment's mood (Amica's prevExpression rule). Without this,
    // an unlabeled closing segment snaps back to the base (dominant-segment)
    // emotion mid-speech — e.g. a pout→softening reply re-pouts at the softening.
    let previousEmotion = staged.base.emotion
    return staged.segments.map((segment, index) => {
      const emotion = typeof segment.emotion === 'string' && segment.emotion
        ? segment.emotion
        : previousEmotion
      previousEmotion = emotion
      return {
        ...staged.base,
        ...segment,
        emotion,
        turnId: staged.turnId,
        motionPlan: segment.motionPlan ?? (index === 0 ? staged.base.motionPlan : undefined),
      } as CharacterIntent
    })
  }

  private suppressRepeatedGesture(intent: CharacterIntent, timestamp: number): CharacterIntent {
    if (!intent.motionPlan) return intent
    const signature = motionSignature(intent.motionPlan)
    if (!signature) return { ...intent, motionPlan: undefined }
    const previous = this.recentGestures.get(signature) ?? -Infinity
    this.pruneRecentGestures(timestamp)
    if (timestamp - previous < this.repeatWindowMs) return { ...intent, motionPlan: undefined }
    this.recentGestures.set(signature, timestamp)
    return intent
  }

  private pruneRecentGestures(timestamp: number): void {
    for (const [signature, acceptedAt] of this.recentGestures) {
      if (timestamp - acceptedAt >= this.repeatWindowMs) this.recentGestures.delete(signature)
    }
  }
}

function motionSignature(value: unknown): string {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return ''
  const steps = (value as Record<string, unknown>).steps
  if (!Array.isArray(steps)) return ''
  return steps.map(step => {
    if (!step || typeof step !== 'object') return ''
    const record = step as Record<string, unknown>
    return `${String(record.primitive ?? '')}:${Math.round(Number(record.intensity ?? 0) * 4)}`
  }).filter(Boolean).join('|')
}

function withLocalSemanticChoreography(
  intent: CharacterIntent,
  rotation: Map<string, { start: number; at: number }>,
  timestamp: number,
  ordinal = 0,
): CharacterIntent {
  if (!intent.behavior || ['idle', 'listen'].includes(intent.behavior)) return intent
  const emotion = (intent.emotion || 'neutral').toLowerCase()
  const behavior = intent.behavior.toLowerCase()
  const candidates = BEHAVIOR_BEATS[behavior] ?? emotionBeats(emotion) ?? emotionBeats('neutral') ?? []
  const turnHash = [...(intent.turnId || emotion)]
    .reduce((value, character) => ((value * 31) + character.charCodeAt(0)) >>> 0, 7)
  // 2026-09-15 (真人感 > 灵动): the hash was the turnId ALONE, so every segment of
  // one turn picked the identical beat grid, the identical jitter and the
  // identical onset wobble — a rhythmic motif replayed three times in a row,
  // which is one of the ways animation reads as animation. Mixing the segment
  // ordinal keeps the turn-level variety (rotation memory still applies) while
  // letting each segment phrase differently, the way a person does not deliver
  // three sentences on one metronome.
  const hash = (turnHash ^ Math.imul(ordinal + 1, 0x9e3779b1)) >>> 0
  // A — cross-turn rotation memory: consecutive same behavior|emotion beats
  // must not reuse the last rotation start (the old pure turnId hash let
  // back-to-back turns replay the identical family order).
  const rotationKey = `${behavior}|${emotion}`
  const lastRotation = rotation.get(rotationKey)
  let start = hash % candidates.length
  if (lastRotation !== undefined && timestamp - lastRotation.at < ROTATION_MEMORY_MS && lastRotation.start === start) {
    start = (start + 1 + ((hash >>> 5) % Math.max(1, candidates.length - 1))) % candidates.length
  }
  rotation.set(rotationKey, { start, at: timestamp })
  const ordered = candidates.map((_, index) => candidates[(index + start) % candidates.length])
  const durationMs = Math.round(clamp(intent.durationMs ?? 1_800, 600, 30_000))
  const beatCount = durationMs >= 5_500 ? 3 : durationMs >= 1_800 ? 2 : 1
  // Beat-order shaping: onset softer, middle strongest, close softer. A single
  // beat IS the accent, so it plays at the phrase peak — the old fixed 0.9 for
  // index 0 meant a one-beat line could not reach its own nominal peak at all.
  const beatOrders = beatCount === 1 ? [1] : beatCount === 2 ? [0.9, 1] : [0.9, 1, 0.82]
  // Jitter the beat positions off the fixed [0.06,0.42,0.72] grid with the
  // turn hash: real co-speech beats land on prosodic stress, not on a
  // metronome. The last beat of a long line keeps a wider floor (>0.62 of the
  // utterance) so the closing gesture still lands in the late tail.
  const fractions = (beatCount === 3 ? [0.06, 0.42, 0.72]
    : beatCount === 2 ? [0.08, 0.58] : [0.12]).map((fraction, index) => {
    const last = index === beatCount - 1
    const wobble = (((hash >>> (index * 3)) & 1) === 1 ? 0.07 : -0.07) * (last ? 0.4 : 1)
    return clamp(fraction + wobble, last ? 0.62 : 0.04, 0.85)
  }).sort((left, right) => left - right)
  // 2026-09-08 calibration follow-up: the redesigned primitive peaks were
  // validated at FULL probe amplitude, but co-speech beats multiplied them
  // down to 0.34-0.76 — a 13.5deg tilt played as ~5deg (invisible at window
  // size; 真机 turn 你喜欢吃什么 read as "no motion"). Flooring the beat
  // intensity fixed that, but clamping the input straight into [0.62, 0.92]
  // pinned 89.5% of measured real outputs at the floor, so intensity became a
  // no-op and every gesture came out the same size ("动作都是同一套").
  // 2026-09-15: remap the observed input domain onto the SAME band instead of
  // clamping it. Limits unchanged; the typical turn now reaches the peak the
  // calibration validated rather than 84% of it, and level differences survive.
  const desired = clamp(
    (intent.intensity ?? 0.5) * 0.55 + (intent.energy ?? 0.5) * 0.4,
    0,
    1,
  )
  const phrasePeak = VISIBLE_FLOOR + (VISIBLE_CEIL - VISIBLE_FLOOR)
    * clamp((desired - INPUT_LOW) / (INPUT_HIGH - INPUT_LOW), 0, 1)
  let sourceSteps = [...(intent.motionPlan?.steps ?? [])]
    .sort((left, right) => left.atMs - right.atMs)
    .slice(0, 3)
  const needsCompletion = sourceSteps.length < beatCount
    || (sourceSteps.at(-1)?.atMs ?? 0) < durationMs * 0.48
  if (intent.motionPlan && !needsCompletion) return intent
  // A full three-step LLM plan can still be front-loaded. Keep its first two
  // semantic choices and reserve one slot for a later conversational beat.
  if (sourceSteps.length >= beatCount && (sourceSteps.at(-1)?.atMs ?? 0) < durationMs * 0.48) {
    sourceSteps = sourceSteps.slice(0, Math.max(0, beatCount - 1))
  }
  // B — subset sampling: skip occupied candidates AND mirror twins of anything
  // already in the plan (one axis, one direction per segment — the 09-07 flip
  // lesson). Second pass relaxes the mirror rule rather than under-filling a
  // long line.
  const occupied = new Set(sourceSteps.map(step => step.primitive))
  const blockedByMirror = new Set(
    [...occupied].map(primitive => MIRROR_BEAT[primitive]).filter(Boolean),
  )
  const missingCount = Math.max(0, beatCount - sourceSteps.length)
  const picked: MotionPrimitive[] = []
  for (const allowMirrors of [false, true]) {
    for (const candidate of ordered) {
      if (picked.length >= missingCount) break
      if (picked.includes(candidate) || occupied.has(candidate)) continue
      if (!allowMirrors && blockedByMirror.has(candidate)) continue
      picked.push(candidate)
    }
    if (picked.length >= missingCount) break
  }
  const supplementalFractions = fractions
    .filter(fraction => !sourceSteps.some(step =>
      Math.abs(step.atMs - durationMs * fraction) <= durationMs * 0.14))
    .sort((left, right) => right - left)
    .slice(0, missingCount)
    .sort((left, right) => left - right)
  const steps = supplementalFractions.map((fraction, index) => {
    const atMs = Math.round(durationMs * fraction)
    const available = Math.max(120, durationMs - atMs)
    const primitive = picked[index]
      ?? ordered.find(candidate => !occupied.has(candidate))
      ?? ordered[index % Math.max(1, ordered.length)]
    occupied.add(primitive)
    return {
      atMs,
      durationMs: Math.round(Math.min(2_200, Math.max(900, durationMs * 0.18), available)),
      primitive,
      // The floor is relative to this phrase's peak, so the beat order and the
      // hash jitter actually shape the rhythm instead of being clamped away.
      intensity: clamp(phrasePeak * (beatOrders[index] ?? 0.82)
        * (0.85 + (((hash >>> (index * 4)) & 7) / 7) * 0.3),
      phrasePeak * BEAT_FLOOR_RATIO, VISIBLE_CEIL),
    }
  })
  return {
    ...intent,
    motionPlan: {
      durationMs,
      steps: [...sourceSteps, ...steps]
        .sort((left, right) => left.atMs - right.atMs)
        .slice(0, 3),
    },
  }
}

function alignIntentToDuration(intent: CharacterIntent, durationMs: number): CharacterIntent {
  const decodedDuration = Math.round(clamp(durationMs, 300, 120_000))
  if (!intent.motionPlan) return { ...intent, durationMs: decodedDuration }
  const planDuration = Math.round(clamp(decodedDuration, 300, 30_000))
  const sourceDuration = Math.max(300, intent.motionPlan.durationMs)
  const scale = planDuration / sourceDuration
  const steps = intent.motionPlan.steps.map(step => {
    const atMs = Math.round(clamp(step.atMs * scale, 0, planDuration - 120))
    const available = Math.max(120, planDuration - atMs)
    return {
      ...step,
      atMs,
      durationMs: Math.round(Math.min(2_500, Math.max(120, step.durationMs * scale), available)),
    }
  })
  return {
    ...intent,
    durationMs: decodedDuration,
    motionPlan: { durationMs: planDuration, steps },
  }
}

/**
 * The line the voice actually performs, or null when the segment carries none.
 *
 * When a character speaks a different language than the reader, the audio
 * follows `speech_text` while the subtitle follows `text`. Cue timing has to
 * count the spoken characters — measuring against the subtitle's length would
 * space every cue against a clip it does not belong to. Null is preserved
 * (rather than folded into "") because callers distinguish "no text" from "an
 * empty line", and that distinction predates this field.
 */
function performedText(segment: Record<string, unknown> | undefined): string | null {
  const speech = typeof segment?.speech_text === 'string' ? segment.speech_text.trim() : ''
  if (speech) return speech
  return typeof segment?.text === 'string' ? segment.text : null
}

function segmentWeight(segment: Record<string, unknown> | undefined): number {
  const text = performedText(segment) ?? ''
  return Math.max(1, Math.sqrt(Math.max(1, [...text].length)))
}

function estimateSegmentMs(segment: Record<string, unknown> | undefined): number {
  const explicit = typeof segment?.durationMs === 'number' ? segment.durationMs : NaN
  if (Number.isFinite(explicit)) return clamp(explicit, 300, 30_000)
  const text = performedText(segment)
  return clamp(320 + (text === null ? 8 : [...text].length) * 95, 500, 3_200)
}

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value))
}
