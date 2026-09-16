import type { ResolvedMotionStyle } from './MotionStyle'
import { createSeededRandom, type RandomSource } from './SeededRandom.ts'

/** Stance axes the spring simulates. tail.z is here so the tail answers the
 *  same impulse the head and body do — it is not an independent oscillator. */
const MICRO_AXES = ['head.x', 'head.y', 'head.z', 'body.x', 'body.y', 'body.z', 'tail.z'] as const
const MICRO_ZERO = (): Record<string, number> =>
  Object.fromEntries(MICRO_AXES.map(axis => [axis, 0]))

/** How far each axis travels at full impulse, in its own logical units. */
const MICRO_RANGE: Record<string, number> = {
  'head.x': 4.2, 'head.y': 0.9, 'head.z': 3.0,
  'body.x': 3.0, 'body.y': 1.2, 'body.z': 1.6, 'tail.z': 4.0,
}

/** The projection: one lateral impulse (yaw) + one vertical impulse (pitch).
 *  The body counter-rotates against the head (natural for a torso) and the tail
 *  trails it, which is why those gains are negative. */
const STANCE_SHAPE: Record<string, { lateral: number; vertical: number }> = {
  'head.x': { lateral: 1.0, vertical: 0.18 },
  'head.z': { lateral: 0.42, vertical: 0.0 },
  'head.y': { lateral: -0.15, vertical: 1.0 },
  'body.x': { lateral: -0.35, vertical: 0.0 },
  'body.z': { lateral: -0.28, vertical: 0.0 },
  'body.y': { lateral: 0.0, vertical: 0.5 },
  // Same sign as head.x: the authored primitives already drag the tail the
  // way the head leans (tilt_left carries tail.z negative), so the stance must
  // not answer in the opposite direction or the two layers fight.
  'tail.z': { lateral: 0.6, vertical: 0.4 },
}

/** Per-axis spring rate multiplier — lower = heavier = later. */
const MICRO_FREQ_SCALE: Record<string, number> = { 'tail.z': 0.5 }

export interface SpeechPerformanceSample {
  headX: number
  headY: number
  headZ: number
  bodyX: number
  bodyY: number
  bodyZ: number
  /** Voice-locked ear language. The idle layer has had an ear channel all
   *  along (IdleBehaviorController.earLeftForward); speech had none, so a cat
   *  model's most expressive part went dead the moment she started talking —
   *  which is what "不够生动，没有可爱感" looks like mechanically. */
  earLeftForward: number
  earRightForward: number
  /** Tail root, voice-locked and small: the tip lives in the inertial chain. */
  tailZ: number
  weight: number
  state: 'idle' | 'speaking' | 'releasing'
}

/**
 * Continuous speech posture, v2: organic micro-drift instead of fixed
 * sinusoids. A slow spring wanders toward random per-axis targets (same
 * architecture as the validated BodySwayController) while a phrase-energy
 * envelope breathes the amplitude with the voice. Prosody accent nods are
 * kept from v1. Together this removes the periodic left-right swing that
 * read as mechanical.
 */
export class SpeechPerformanceController {
  private elapsed = 0
  private releaseStartedAt = 0
  private previousAudioLevel = 0
  private levelEnvelope = 0
  private state: SpeechPerformanceSample['state'] = 'idle'
  private style: Pick<ResolvedMotionStyle, 'speechAccentGain'> = { speechAccentGain: 1 }
  private beatPhase = 0
  private primaryPhase = 0
  private random: RandomSource
  private baseSeed: number
  private micro: Record<string, number> = MICRO_ZERO()
  private microVelocity: Record<string, number> = MICRO_ZERO()
  private microTarget: Record<string, number> = MICRO_ZERO()
  private microHoldUntil = 0
  private microFreq = 0.38
  /** Speaking episodes this instance has started (see setSpeaking). */
  private episodes = 0

  constructor(seed = 1) {
    this.baseSeed = seed
    this.random = createSeededRandom(seed)
  }
  configure(style: Pick<ResolvedMotionStyle, 'speechAccentGain'>): void {
    this.style = style
  }

  setSpeaking(speaking: boolean): void {
    if (speaking) {
      if (this.state !== 'speaking') {
        this.elapsed = 0
        // 2026-09-15 (真人感 > 灵动): the RNG was seeded once and every later
        // episode drew from the SAME continuing sequence, while reset() also
        // replayed it from the start. A session therefore reproduced the same
        // stance wander turn after turn — measured on the real app: the ambient
        // layer held head.x positive (0.5..5.6, never crossing) for a whole
        // utterance, and the user read it as "为什么总是往左". Re-seeding per
        // episode lets each utterance wander on its own — the way a person does
        // not re-perform one idle drift.
        //
        // The offset is (episodes - 1), so the FIRST episode keeps drawing from
        // baseSeed exactly as before: the scenario baselines are calibrated
        // against that one trajectory (see performance-pipeline-harness) and
        // must not be invalidated by a variety fix.
        this.episodes += 1
        this.random = createSeededRandom((this.baseSeed + (this.episodes - 1) * 0x9e3779b1) >>> 0)
      }
      this.state = 'speaking'
    } else if (this.state === 'speaking') {
      this.state = 'releasing'
      this.releaseStartedAt = this.elapsed
    }
  }

  reset(): void {
    this.elapsed = 0
    this.releaseStartedAt = 0
    this.previousAudioLevel = 0
    this.levelEnvelope = 0
    this.beatPhase = 0
    this.state = 'idle'
    this.episodes = 0
    this.random = createSeededRandom(this.baseSeed)
    for (const key of Object.keys(this.micro)) {
      this.micro[key] = 0
      this.microVelocity[key] = 0
      this.microTarget[key] = 0
    }
    this.microHoldUntil = 0
  }

  update(dt: number, audioLevel: number): SpeechPerformanceSample {
    this.elapsed += Math.max(0, dt)
    const delta = Math.max(0, dt)
    const level = clamp(audioLevel, 0, 1)
    // Phrase-energy envelope: fast attack, slow release. The sway amplitude
    // breathes with the voice instead of running at a constant volume.
    const envRate = level > this.levelEnvelope ? 3.2 : 1.4
    this.levelEnvelope += (level - this.levelEnvelope) * (1 - Math.exp(-delta * envRate))
    const swayScale = 0.62 + 0.38 * this.levelEnvelope
    const onsetEnvelope = this.state === 'speaking'
      ? smoothstep(Math.min(1, this.elapsed / 0.22))
      : 0
    const releaseElapsed = this.state === 'releasing'
      ? this.elapsed - this.releaseStartedAt
      : 0
    const releaseEnvelope = this.state === 'releasing'
      ? 1 - smoothstep(Math.min(1, releaseElapsed / 0.48))
      : this.state === 'speaking' ? 1 : 0
    if (this.state === 'releasing' && releaseEnvelope <= 0.001) this.state = 'idle'

    // Organic micro-drift: a fresh head stance every 1.8-3.4s — Neuro
    // reference (25-tile grids across 2 stream days): the HEAD re-poses
    // almost every sample (tilts ±10-15deg, chin up/down, turns) while the
    // TORSO stays put. So head ranges are generous and frequent, body ranges
    // stay small: motion density lives in the head, not the trunk.
    // Head re-posing is ACCENT-GATED, not timer-gated: a new head stance is
    // only picked when the voice energy is rising (a prosodic beat), with a
    // grace re-pick if silence stretches. Random head motion uncorrelated
    // with speech reads as baffling twitching; accent-locked motion reads as
    // the head punctuating the sentence. The 0.04 threshold sits just above
    // lip-sync noise on a held vowel so ordinary drift alone cannot re-pose
    // the head, but a genuine onset (any syllable attack) fires instantly.
    const levelRise = Math.max(0, level - this.previousAudioLevel)
    if (this.elapsed >= this.microHoldUntil
      && (levelRise > 0.04 || this.elapsed >= this.microHoldUntil + 1.6)) {
      const pick = (range: number) => (this.random() * 2 - 1) * range
      // WHOLE-BODY COORDINATION (2026-09-15): a re-pose draws TWO impulses — one
      // lateral (the head turns, the body counter-rotates, the tail drags) and
      // one vertical (pitch, a small settle) — and every axis is a FIXED
      // PROJECTION of them (STANCE_SHAPE). The parts therefore share a cause.
      //
      // Before this, each of the six axes drew its own independent random walk.
      // Measured on the real app that produced head.x vs head.z = 0.06 and
      // head.x vs tail = -0.07: four visible parts moving as four parts, which
      // is what "不像一个整体" is. Deriving channels from one source is what
      // creates the read (positive control: tail.z, authored from the same
      // gesture frames as head.z, already correlated 0.66 while the head's own
      // two axes sat at 0.06).
      const lateral = pick(1)
      const vertical = pick(1)
      for (const [axis, shape] of Object.entries(STANCE_SHAPE)) {
        const range = MICRO_RANGE[axis] ?? 0
        const desired = clamp(shape.lateral * lateral + shape.vertical * vertical, -1, 1) * range
        // Comfort-gated: cap the leap so a re-pose glides instead of snapping.
        const from = this.micro[axis] ?? 0
        const maxLeap = range * 1.1
        this.microTarget[axis] = from + Math.max(-maxLeap, Math.min(maxLeap, desired - from))
      }
      // 2026-09-05 retiering (user-validated live via parameter probe): the
      // old stances (head.x 3.2, body.x 1.1) sat under the Neuro reference
      // this controller cites — speech read as "small head drifting". New
      // daily-speech tier: head re-poses reach the ±10-15deg reference band
      // (head.x 4.2 x2.6 scale ≈ ±11deg peak), torso is a first-class
      // channel (±6-7deg peaks); high-arousal energy gain lifts these into
      // the performance tier. head.y pitch stays small — vertical drift is
      // the accent channel's job (accentY), not the stance's. Cadence
      // tightened to 1.5-2.9s so the head re-poses ~2x more often.
      this.microFreq = 0.48 + this.random() * 0.1
      this.microHoldUntil = this.elapsed + 1.5 + this.random() * 1.4
    }
    for (const key of Object.keys(this.micro)) {
      // Mass-ordered lag: the tail is the heaviest part on this rig and gets a
      // slower spring, so it trails the impulse instead of pivoting with it.
      const omega = Math.PI * 2 * this.microFreq * (MICRO_FREQ_SCALE[key] ?? 1)
      // Damping 0.85: near-critical. The 0.72 "bounce" tuning measurably
      // whips the head (120deg/s velocity reversals in adjacent frames at
      // ±6deg stances — the live "snaps to one side then bounces back"
      // report). Real head re-poses commit quickly (0.48Hz puts arrival
      // ~1s out) but never overshoot hard enough to reverse direction
      // within two frames; they land and settle.
      const acceleration = (this.microTarget[key] - this.micro[key]) * omega * omega
        - 2 * 0.85 * omega * this.microVelocity[key]
      this.microVelocity[key] += acceleration * delta
      this.micro[key] += this.microVelocity[key] * delta
    }

    // Primary sway: a slow, small presence oscillator — visible only because
    // everything else is stiller now. Neuro reference: life lives in the face
    // and voice, not in a constantly swinging torso.
    const primaryRate = 0.9 + Math.sin(this.elapsed * 0.31) * 0.2
    this.primaryPhase += primaryRate * delta
    const primary = Math.sin(this.primaryPhase)
    const beatRate = 1.55 + Math.sin(this.elapsed * 0.37) * 0.4
    this.beatPhase += Math.PI * 2 * beatRate * Math.max(0, dt)
    const beat = Math.max(0, Math.sin(this.beatPhase))
    const accentEnvelope = clamp(levelRise * 2.8 + level * beat * 0.32, 0, 1)
      * this.style.speechAccentGain * (0.4 + 0.6 * this.levelEnvelope)
    this.previousAudioLevel += (level - this.previousAudioLevel)
      * (1 - Math.exp(-delta * 12))

    const weight = this.state === 'speaking'
      ? onsetEnvelope
      : this.state === 'releasing' ? releaseEnvelope : 0
    // Voice energy uses the SMOOTHED envelope, never the raw frame level:
    // raw level hops per frame (0.3 -> 0.55 on an accent, back the next
    // frame) and amplitude-modulating the settled micro stance by it
    // produced single-frame spikes of ~60deg/s — the live "head whips to
    // one side and bounces back" report. The envelope (attack 3.2/s,
    // release 1.4/s) follows prosody at human speed.
    const voiceEnergy = 0.72 + this.levelEnvelope * 0.68
    const amp = swayScale * voiceEnergy * weight
    const accentY = accentEnvelope * 2.6
    const accentBody = accentEnvelope * 1.2
    // Ear + tail answer EVERY emphasis, not just the scheduled beats — this is
    // the layer that fills the gaps between beats, and on a cat model the ears
    // are the strongest cuteness signal per degree of travel (calibration:
    // ±1 on Param239/250 reads clearly). Kept on the SMOOTHED envelope for the
    // same reason accentY is (the raw frame level produced 60deg/s spikes), and
    // deliberately asymmetric — two ears moving in perfect lockstep reads as a
    // mechanism, one ear leading reads as an animal.
    // Ear budget: the ear channel is only ±1 wide and THREE writers sum into it
    // (emotion stance, this voice accent, the beat primitives), so the peak has
    // to be apportioned or the ear just pins at its stop again — which is the
    // defect this fix is undoing. Budget: stance ≤0.4, voice ≤0.29, beat ≤0.5.
    const earAccent = accentEnvelope * (0.2 + this.levelEnvelope * 0.15) * weight
    // Ear stance: when the head leans, the low-side ear folds and the high side
    // perks — the same language the tilt primitives speak. Without it the ears
    // answered only the voice envelope and measured r=0.00 against the head's
    // tilt while everything else followed the impulse. Kept small because the
    // ear channel is ±1 and three writers already sum into it (see the budget
    // note above).
    const tailAccent = accentEnvelope * 3.2 * weight
    const earStance = this.micro['head.z'] * 0.07 * weight
    return {
      headX: (primary * 1.1 + this.micro['head.x'] * 2.6) * amp,
      headY: (this.micro['head.y'] * swayScale + accentY) * weight,
            // Same phase as head.x on purpose: a head turning and tilting are one
      // movement seen on two axes. This used to be a half-rate, phase-shifted
      // oscillator, which is why the head's own axes measured 0.06.
      headZ: (primary * 0.55 + this.micro['head.z'] * 1.7) * amp,
      bodyX: (-primary * 0.55 + this.micro['body.x'] * 2.2) * amp,
      bodyY: (this.micro['body.y'] * swayScale + accentBody) * weight,
      bodyZ: (-primary * 0.35 + this.micro['body.z'] * 1.6) * amp,
      // Sign matches the tilt primitives: leaning right presses the RIGHT ear and
      // perks the LEFT. (Getting this backwards is invisible in isolation and
      // shows up as r=-0.76 between the head's tilt and the left ear.)
      earLeftForward: earAccent + earStance,
      earRightForward: earAccent * 0.78 - earStance,
      tailZ: tailAccent + this.micro['tail.z'] * 1.6 * weight,
      weight,
      state: this.state,
    }
  }
}

function smoothstep(value: number): number {
  const t = clamp(value, 0, 1)
  return t * t * (3 - 2 * t)
}

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value))
}
