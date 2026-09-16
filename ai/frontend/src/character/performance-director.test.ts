import assert from 'node:assert/strict'
import test from 'node:test'

import { PerformanceDirector } from './performance/PerformanceDirector.ts'
import type { MotionPlan } from './MotionAction.ts'

const base = {
  turnId: 'turn-1',
  emotion: 'happy',
  behavior: 'speak',
  intensity: 0.55,
  attention: 'user' as const,
  energy: 0.55,
}

test('speech segments are anchored to actual playback duration', () => {
  let now = 1_000
  const director = new PerformanceDirector(() => now)
  director.stage(base, [
    { text: '短句。', emotion: 'happy', behavior: 'speak' },
    { text: '这是明显更长的第二句话，用来验证按文本权重分配真实音频时间。', emotion: 'playful', behavior: 'speak' },
  ])

  assert.deepEqual(director.update(), [], 'intent should wait briefly for real audio timing')
  director.onAudioStart('turn-1', 4_000)
  assert.equal(director.update()[0]?.emotion, 'happy')

  now += 700
  assert.deepEqual(director.update(), [])
  now += 500
  assert.equal(director.update()[0]?.emotion, 'playful')
})

test('staged speech performance does not start before decoded audio playback', () => {
  let now = 0
  const director = new PerformanceDirector(() => now, { audioWaitMs: 240 })
  director.stage(base)

  now = 5_000
  assert.deepEqual(director.update(), [])

  director.onAudioStart('turn-1', 2_000)
  assert.equal(director.update()[0]?.turnId, 'turn-1')
})

test('a newer turn cancels all pending cues from the superseded turn', () => {
  let now = 0
  const director = new PerformanceDirector(() => now)
  director.stage(base, [
    { text: 'first', emotion: 'happy', behavior: 'speak' },
    { text: 'second', emotion: 'surprised', behavior: 'speak' },
  ])
  director.onAudioStart('turn-1', 2_000)
  assert.equal(director.update().length, 1)

  director.stage({ ...base, turnId: 'turn-2', emotion: 'calm' }, [
    { text: 'replacement', emotion: 'calm', behavior: 'speak' },
  ])
  director.onAudioStart('turn-2', 800)
  assert.equal(director.update()[0]?.turnId, 'turn-2')

  now = 3_000
  assert.equal(director.update().some(cue => cue.turnId === 'turn-1'), false)
})

test('repeated LLM gestures are suppressed inside the Soullink-style repeat window', () => {
  let now = 0
  const director = new PerformanceDirector(() => now, { repeatWindowMs: 6_000 })
  const motionPlan: MotionPlan = {
    durationMs: 800,
    steps: [{ atMs: 0, durationMs: 600, primitive: 'nod', intensity: 0.6 }],
  }

  director.stage({ ...base, motionPlan })
  director.onAudioUnavailable('turn-1')
  now = 300
  const first = director.update()[0]
  assert.ok(first.motionPlan)

  now = 1_000
  director.stage({ ...base, turnId: 'turn-2', motionPlan })
  director.onAudioUnavailable('turn-2')
  now = 1_300
  const repeated = director.update()[0]
  assert.ok(repeated.motionPlan, 'a repeated LLM gesture must degrade to local choreography')
  assert.notDeepEqual(repeated.motionPlan, motionPlan)

  now = 7_100
  director.stage({ ...base, turnId: 'turn-3', motionPlan })
  director.onAudioUnavailable('turn-3')
  now = 7_400
  assert.ok(director.update()[0].motionPlan)
})

test('audio end drops future speech cues and stale audio cannot revive them', () => {
  let now = 0
  const director = new PerformanceDirector(() => now)
  director.stage(base, [
    { text: 'one', emotion: 'happy', behavior: 'speak' },
    { text: 'two', emotion: 'sad', behavior: 'speak' },
  ])
  director.onAudioStart('turn-1', 3_000)
  assert.equal(director.update().length, 1)

  director.onAudioEnd('turn-1')
  now = 4_000
  assert.deepEqual(director.update(), [])
  director.onAudioStart('turn-old', 1_000)
  assert.deepEqual(director.update(), [])
})

test('fast audio decode is retained when playback starts before intent delivery', () => {
  let now = 500
  const director = new PerformanceDirector(() => now)
  director.onAudioStart('turn-1', 2_400)
  now = 520
  director.stage(base, [
    { text: 'first', emotion: 'happy', behavior: 'speak' },
    { text: 'second sentence', emotion: 'surprised', behavior: 'speak' },
  ])

  assert.equal(director.update()[0]?.emotion, 'happy')
})

test('late audio timing does not replay a fallback cue that already fired', () => {
  let now = 0
  const director = new PerformanceDirector(() => now, { audioWaitMs: 240 })
  director.stage(base, [
    { text: 'first', emotion: 'happy', behavior: 'speak' },
    { text: 'second', emotion: 'surprised', behavior: 'speak' },
  ])
  director.onAudioUnavailable('turn-1')

  now = 260
  assert.equal(director.update()[0]?.emotion, 'happy')

  now = 400
  director.onAudioStart('turn-1', 2_000)
  assert.deepEqual(director.update(), [], 'the first semantic beat must not fire twice')

  now = 1_400
  assert.equal(director.update()[0]?.emotion, 'surprised')
})

test('speech gets duration-aware local choreography when the LLM omits motion', () => {
  let now = 0
  const director = new PerformanceDirector(() => now)
  director.stage(base)
  director.onAudioUnavailable('turn-1')
  now = 300
  const expressive = director.update()[0]

  assert.ok(expressive.motionPlan)
  assert.equal(expressive.motionPlan!.steps.length, 1)
  // 2026-09-08 calibration follow-up: beats used to attenuate to <=0.55 of
  // the calibrated peaks and real turns read as "no motion" (真机 你喜欢
  // 吃什么). 2026-09-15: the PHRASE PEAK stays inside the calibrated band so a
  // gesture is always readable — what changed is that the level now follows the
  // input instead of being pinned at the floor (89.5% of measured real
  // segments landed exactly on it). Readability is still governed by beat
  // DURATION (>=850ms locks), not by amplitude suppression.
  assert.ok(expressive.motionPlan!.steps[0].intensity >= 0.62)
  assert.ok(expressive.motionPlan!.steps[0].intensity <= 0.92)

  now = 1_000
  director.stage({ ...base, turnId: 'turn-neutral', emotion: 'neutral' })
  director.onAudioUnavailable('turn-neutral')
  now = 1_300
  const neutralIntent = director.update()[0]
  // Neutral speech still gets a gesture so speaking never looks frozen.
  assert.ok(neutralIntent.motionPlan)
  assert.equal(neutralIntent.motionPlan!.steps.length, 1)
  assert.ok(neutralIntent.motionPlan!.steps[0].intensity >= 0.62)
})

test('a three-beat line keeps its internal dynamics instead of one flat level', () => {
  let now = 0
  const director = new PerformanceDirector(() => now)
  director.stage({ ...base, turnId: 'turn-dynamics' }, [
    { text: '这是一句足够长的话，用来触发三拍编排，并验证这句话内部有没有力度层次。', durationMs: 7_000 },
  ])
  director.onAudioStart('turn-dynamics', 7_000, 0)

  const intent = director.update()[0]
  assert.ok(intent.motionPlan)
  const intensities = intent.motionPlan!.steps.map(step => step.intensity)
  assert.equal(intensities.length, 3)
  // 2026-09-15 amplitude rewire: the absolute 0.62 floor used to swallow the
  // beat-order multipliers (0.9 and 0.82 both land under it), so every beat of
  // a line played at the same size — 98.1% of closing beats sat exactly on the
  // floor and 19 of 57 measured real phrases had no shape at all. The floor is
  // now relative to the phrase peak, so a line must show a level difference.
  const spread = Math.max(...intensities) / Math.min(...intensities)
  assert.ok(spread >= 1.2, `beats should differ in level, got ${intensities.join(', ')}`)
  assert.ok(Math.max(...intensities) <= 0.92)
  // ...and the quietest beat must not fall out of the calibrated band either.
  assert.ok(Math.min(...intensities) >= 0.62 * 0.72)
})

test('same-mood consecutive turns rotate the beat family instead of replaying it', () => {
  let now = 0
  const director = new PerformanceDirector(() => now)
  director.stage({ ...base, turnId: 'turn-rot-a', emotion: 'playful' })
  director.onAudioUnavailable('turn-rot-a')
  now = 400
  const first = director.update()[0]
  const firstBeats = first!.motionPlan!.steps.map(step => step.primitive)

  now = 900
  director.stage({ ...base, turnId: 'turn-rot-b', emotion: 'playful' })
  director.onAudioUnavailable('turn-rot-b')
  now = 1_300
  const second = director.update()[0]
  const secondBeats = second!.motionPlan!.steps.map(step => step.primitive)

  // 2026-09-08 variety rewire A: rotation memory — the second turn's lead
  // beat must differ from the first turn's lead beat (the old pure turnId
  // hash let back-to-back same-mood turns replay the identical family).
  assert.notEqual(secondBeats[0], firstBeats[0])
})

test('mirror twins never share one co-speech plan (同轴不翻转)', () => {
  const MIRROR: Record<string, string> = {
    tilt_left: 'tilt_right', tilt_right: 'tilt_left',
    look_left: 'look_right', look_right: 'look_left',
    lean_forward: 'lean_back', lean_back: 'lean_forward',
  }
  let now = 0
  const director = new PerformanceDirector(() => now)
  // playful's pool deliberately holds both tilt directions — the sampler
  // must still keep one direction per plan across many consecutive turns.
  for (let index = 0; index < 12; index += 1) {
    const turnId = `mirror-${index}`
    director.stage({ ...base, turnId, emotion: 'playful' })
    director.onAudioUnavailable(turnId)
    now += 30_000
    const cue = director.update()[0]
    const primitives = cue.motionPlan!.steps.map(step => step.primitive as string)
    for (const primitive of primitives) {
      const twin = MIRROR[primitive]
      if (twin) {
        assert.equal(
          primitives.includes(twin), false,
          `${primitive} and ${twin} shared plan ${turnId}`,
        )
      }
    }
  }
})

test('ordinary decoded speech receives a second conversational beat before it becomes a monologue', () => {
  const director = new PerformanceDirector(() => 0)
  director.stage({ ...base, turnId: 'turn-medium', emotion: 'neutral' })
  director.onAudioStart('turn-medium', 2_600)

  const cue = director.update()[0]
  assert.equal(cue.motionPlan?.steps.length, 2)
  assert.ok((cue.motionPlan?.steps[1].atMs ?? 0) >= 1_200)
  assert.ok((cue.motionPlan?.steps[0].intensity ?? 0) >= 0.3)
  assert.ok(
    (cue.motionPlan?.steps[0].durationMs ?? 0) >= 850,
    'ordinary speech posture should remain readable instead of flicking',
  )
})

test('decoded long speech distributes multiple expression-compatible body beats', () => {
  let now = 0
  const director = new PerformanceDirector(() => now)
  director.stage({ ...base, turnId: 'turn-long', emotion: 'shy' })
  director.onAudioStart('turn-long', 9_000)

  const cue = director.update()[0]
  assert.equal(cue.durationMs, 9_000)
  assert.equal(cue.motionPlan?.durationMs, 9_000)
  assert.equal(cue.motionPlan?.steps.length, 3)
  assert.ok(cue.motionPlan!.steps.at(-1)!.atMs > 6_000)
  assert.ok(cue.motionPlan!.steps.every(step => step.durationMs >= 1_000))
})

test('sparse LLM choreography is completed through the later half of speech', () => {
  let now = 0
  const director = new PerformanceDirector(() => now)
  director.stage({
    ...base,
    turnId: 'turn-sparse',
    motionPlan: {
      durationMs: 1_200,
      steps: [{ atMs: 0, durationMs: 500, primitive: 'nod', intensity: 0.45 }],
    },
  })
  director.onAudioStart('turn-sparse', 9_000)

  const cue = director.update()[0]
  assert.equal(cue.motionPlan?.durationMs, 9_000)
  assert.ok((cue.motionPlan?.steps.length ?? 0) >= 2)
  assert.ok(
    (cue.motionPlan?.steps.at(-1)?.atMs ?? 0) >= 9_000 * 0.55,
    'speech should retain a restrained semantic beat after the midpoint',
  )
})

test('a fully populated but front-loaded LLM plan reserves a later speech beat', () => {
  const director = new PerformanceDirector(() => 0)
  director.stage({
    ...base,
    turnId: 'turn-front-loaded',
    motionPlan: {
      durationMs: 2_000,
      steps: [
        { atMs: 0, durationMs: 400, primitive: 'nod', intensity: 0.4 },
        { atMs: 300, durationMs: 400, primitive: 'tilt_left', intensity: 0.4 },
        { atMs: 700, durationMs: 400, primitive: 'lean_forward', intensity: 0.4 },
      ],
    },
  })
  director.onAudioStart('turn-front-loaded', 10_000)

  const cue = director.update()[0]
  assert.equal(cue.motionPlan?.steps.length, 3)
  // The invariant is "the closing gesture lands in the late tail"; the code's
  // own floor is 0.62 of the utterance (the fractions clamp). The previous
  // assertion pinned an absolute 7000 ms, which was one hash realisation rather
  // than the design — it broke as soon as the per-segment hash changed
  // (2026-09-15). Assert the design floor, plus that the reserved beat really
  // is a new gesture rather than one of the source steps.
  assert.ok((cue.motionPlan?.steps.at(-1)?.atMs ?? 0) >= 10_000 * 0.62)
  assert.ok((cue.motionPlan?.steps.at(-1)?.atMs ?? 0) > 700)
})

test('segments of one turn do not share a single rhythm grid', () => {
  let now = 0
  const director = new PerformanceDirector(() => now)
  const segments = [
    { text: '第一段够长，用来触发三拍编排并观察拍点分布。', emotion: 'playful', durationMs: 6_000 },
    { text: '第二段也够长，情绪相同，但节律不应该复制第一段。', emotion: 'playful', durationMs: 6_000 },
  ]
  director.stage({ ...base, turnId: 'turn-rhythm' }, segments)
  director.onAudioStart('turn-rhythm', 6_000, 0)
  const first = director.update()[0]!.motionPlan!.steps
    .map(step => `${step.atMs}:${step.primitive}:${step.intensity.toFixed(4)}`)

  now = 6_000
  director.onAudioStart('turn-rhythm', 6_000, 1)
  const second = director.update()[0]!.motionPlan!.steps
    .map(step => `${step.atMs}:${step.primitive}:${step.intensity.toFixed(4)}`)

  // 2026-09-15 (真人感): the hash was the turnId alone, so every segment of a
  // turn reused the identical onset grid, jitter and rotation — the same
  // rhythmic motif delivered three times. A person does not phrase three
  // sentences on one metronome.
  assert.notDeepEqual(second, first)
})

test('measured segment durations anchor cues exactly (per-clip playback)', () => {
  let now = 1_000
  const director = new PerformanceDirector(() => now)
  director.stage(base, [
    { text: '第一段。', emotion: 'shy', behavior: 'speak', durationMs: 1_500 },
    { text: '第二段。', emotion: 'angry', behavior: 'speak', durationMs: 2_500 },
  ])

  director.onAudioStart('turn-1', 1_500)
  // All-measured path: cue 0 at audio start, cue 1 at start + 1_500 exactly.
  assert.equal(director.update()[0]?.emotion, 'shy')
  assert.deepEqual(director.update(), [])
  now += 1_500
  assert.equal(director.update()[0]?.emotion, 'angry')
})

test('sequential per-clip playback: each clip start re-anchors its cue to now', () => {
  let now = 1_000
  const director = new PerformanceDirector(() => now)
  director.stage(base, [
    { text: '第一段。', emotion: 'shy', behavior: 'speak', durationMs: 1_500 },
    { text: '第二段。', emotion: 'angry', behavior: 'speak', durationMs: 2_500 },
    { text: '第三段。', emotion: 'calm', behavior: 'speak', durationMs: 900 },
  ])

  // Clip 0 starts → cue 0 (shy) fires immediately.
  director.onAudioStart('turn-1', 1_500, 0)
  assert.equal(director.update()[0]?.emotion, 'shy')

  // Clip 1 starts late (real playback ran 2_000ms, not the measured 1_500).
  now += 2_000
  director.onAudioStart('turn-1', 2_500, 1)
  // Cue 1 (angry) is re-anchored to NOW, and cue 2 (calm) follows after 2_500.
  const due = director.update()
  assert.equal(due[0]?.emotion, 'angry')

  now += 2_500
  assert.equal(director.update()[0]?.emotion, 'calm')
})

test('early-fired cue is not re-applied when its clip starts late (no double trigger)', () => {
  let now = 1_000
  const director = new PerformanceDirector(() => now, { repeatWindowMs: 0 })
  director.stage(base, [
    { text: '第一段。', emotion: 'shy', behavior: 'speak', durationMs: 1_500 },
    { text: '第二段。', emotion: 'angry', behavior: 'speak', durationMs: 2_500 },
  ])

  director.onAudioStart('turn-1', 1_500, 0)
  assert.equal(director.update()[0]?.emotion, 'shy')

  // Measurement drift: cue 1 (angry) fires slightly EARLY — before clip 1's
  // real playback actually reaches it.
  now += 1_550
  assert.equal(director.update()[0]?.emotion, 'angry')

  // Clip 1 starts 500ms after cue 1 already fired. The re-anchor must NOT
  // regenerate angry: only the trailing cue (none here) survives.
  now += 500
  director.onAudioStart('turn-1', 2_500, 1)
  assert.deepEqual(director.update(), [], 'angry must not fire twice')
})

test('re-anchor past the last segment leaves no stale cues', () => {
  let now = 1_000
  const director = new PerformanceDirector(() => now)
  director.stage(base, [
    { text: '第一段。', emotion: 'shy', behavior: 'speak', durationMs: 1_500 },
    { text: '第二段。', emotion: 'angry', behavior: 'speak', durationMs: 2_500 },
  ])

  director.onAudioStart('turn-1', 1_500, 0)
  assert.equal(director.update()[0]?.emotion, 'shy')
  now += 1_500
  assert.equal(director.update()[0]?.emotion, 'angry')

  // A straggler clip-start for an index already consumed must not resurrect cues.
  now += 2_600
  director.onAudioStart('turn-1', 900, 1)
  assert.deepEqual(director.update(), [])
})

test('partial measurement falls back to weighted estimation', () => {
  let now = 1_000
  const director = new PerformanceDirector(() => now)
  director.stage(base, [
    { text: '有实测时长', emotion: 'shy', behavior: 'speak', durationMs: 1_000 },
    { text: '这段没有实测时长所以走权重估算', emotion: 'calm', behavior: 'speak' },
  ])
  director.onAudioStart('turn-1', 4_000)
  // Should not throw and should produce both cues via the weight path.
  assert.equal(director.update().length, 1)
})

test('a bilingual segment is timed by the spoken line, not the subtitle', () => {
  // Cue spacing in the fallback path is weighted by character count, so it must
  // count the line the voice performs. The probe measures when the second cue
  // fires rather than assuming the distribution's arithmetic.
  const SPOKEN = 'はい、わかりました。それではまた明日お会いしましょう。'
  const secondCueDelayMs = (second: Record<string, unknown>) => {
    for (let elapsed = 0; elapsed <= 6_000; elapsed += 100) {
      let now = 1_000
      const director = new PerformanceDirector(() => now)
      director.stage(base, [
        { text: '第一段。', emotion: 'shy', behavior: 'speak', durationMs: 500 },
        { text: '第二段。', emotion: 'angry', behavior: 'speak', ...second },
      ])
      director.onAudioStart('turn-1', 6_000)
      director.update()
      now += elapsed
      if (director.update().length > 0) return elapsed
    }
    return Number.POSITIVE_INFINITY
  }

  const spokenGoverns = secondCueDelayMs({ speech_text: SPOKEN })
  const sameLengthAsPlainText = secondCueDelayMs({ text: SPOKEN })
  const subtitleOnly = secondCueDelayMs({})

  // The spoken line is what gets measured...
  assert.equal(spokenGoverns, sameLengthAsPlainText)
  // ...and the four-character subtitle is emphatically not.
  assert.notEqual(spokenGoverns, subtitleOnly)
})

test('segments without emotion inherit the previous segment mood (prevExpression)', () => {
  let now = 1_000
  const director = new PerformanceDirector(() => now)
  director.stage(
    { ...base, emotion: 'pout' },
    [
      { text: '哼，谁要谢谢你了。', emotion: 'pout', behavior: 'speak', durationMs: 1_500 },
      { text: '……不过这次就原谅你啦。', behavior: 'speak', durationMs: 1_500 }, // no emotion
      { text: '下次请我吃饭就行了。', emotion: 'happy', behavior: 'speak', durationMs: 1_200 },
    ],
  )
  director.onAudioStart('turn-1', 4_200)
  assert.equal(director.update()[0]?.emotion, 'pout')
  now += 1_500
  // Unlabeled middle segment inherits pout instead of snapping back to base (also pout
  // here) — assert the inheritance chain explicitly with a different base:
  const d2 = new PerformanceDirector(() => now)
  d2.stage(
    { ...base, turnId: 'turn-2', emotion: 'angry' },
    [
      { text: 'first.', emotion: 'pout', behavior: 'speak', durationMs: 1_000 },
      { text: 'second.', behavior: 'speak', durationMs: 1_000 }, // inherits pout, NOT angry base
      { text: 'third.', emotion: 'calm', behavior: 'speak', durationMs: 1_000 },
    ],
  )
  d2.onAudioStart('turn-2', 3_000)
  assert.equal(d2.update()[0]?.emotion, 'pout')
  now += 1_000
  assert.equal(d2.update()[0]?.emotion, 'pout', 'unlabeled segment inherits previous mood')
  now += 1_000
  assert.equal(d2.update()[0]?.emotion, 'calm')
})

test('emotion switches younger than emotionHoldMs keep the previous mood (beats still fire)', () => {
  let now = 1_000
  const director = new PerformanceDirector(() => now, { emotionHoldMs: 900 })
  director.stage({ ...base, emotion: 'pout' }, [
    { text: 'a', emotion: 'pout', behavior: 'speak', durationMs: 600 },
    { text: 'b', emotion: 'happy', behavior: 'speak', durationMs: 600 },
    { text: 'c', emotion: 'happy', behavior: 'speak', durationMs: 800 },
    { text: 'd', emotion: 'neutral', behavior: 'speak', durationMs: 200 },
  ])

  director.onAudioStart('turn-1', 600, 0)
  assert.equal(director.update()[0]?.emotion, 'pout')

  now += 600 // 600ms into the hold — happy is deferred, not lost
  const held = director.update()[0]
  assert.equal(held?.emotion, 'pout', 'a 0.6s-old mood must not flip the face yet')
  assert.ok(held?.motionPlan, 'held cue still carries its co-speech beats')

  now += 600 // 1.2s since the pout switch — happy applies now (deferred switch lands)
  assert.equal(director.update()[0]?.emotion, 'happy')

  now += 800 // only 0.8s since the happy switch, and the mood is NEUTRAL
  assert.equal(
    director.update()[0]?.emotion, 'neutral',
    'neutral switches are never held — a held angry face during a quiet tail reads stuck',
  )
})

test('a new turn opens with its own mood even under emotion hold', () => {
  let now = 0
  const director = new PerformanceDirector(() => now, { emotionHoldMs: 5_000 })
  director.stage({ ...base, emotion: 'angry' })
  director.onAudioUnavailable('turn-1')
  now = 300
  assert.equal(director.update()[0]?.emotion, 'angry')

  director.stage({ ...base, turnId: 'turn-2', emotion: 'happy' })
  director.onAudioUnavailable('turn-2')
  now = 900
  assert.equal(director.update()[0]?.emotion, 'happy', 'turn boundary resets the hold')
})
