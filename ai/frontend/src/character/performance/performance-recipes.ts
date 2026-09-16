// Single registry for emotion-driven body language.
//
// Two mechanisms read this file (2026-09-05 返璞归真: the phased posture
// scripts were removed — layered stance summing produced same-direction
// pile-ups nobody designed):
//   - AmbientPerformanceEngine applies the emotion's entry from POSTURE_SETS
//     as a STATIC stance bias on the single body track (melted in/out by
//     approachPose — never summed with other oscillators).
//   - PerformanceDirector falls back to `beats` when the LLM motion plan is
//     thin or missing (co-speech beat primitives).
//
// Adding or retuning an emotion's body language happens HERE and nowhere else;
// both mechanisms pick it up on the next frame. Values are calibrated against
// the reference performance — retune deliberately, and extend the scenario
// baselines (performance-scenarios.test.ts) in the same change.
//
// WHY SETS EXIST: shirone's expressionMap collapses emotion families onto one
// face (joyful/cheerful/laughing→星星眼, love/shy/embarrassed→心心眼,
// angry/pout→生气表情, calm/neutral→重置) — body language is the ONLY
// differentiator inside a family. Postures within a family are therefore
// authored to read apart; `calm` MUST have a stance or it is visually
// identical to neutral.
import type { MotionPrimitive } from '../MotionAction.ts'

export type PostureSetName = 'lively' | 'natural'

/** Sustained stance: logical parameter offsets held while the emotion is active. */
type Posture = Readonly<Record<string, number>>

// `cry` and `crying` are two spellings of the same body language — the LLM
// emits both; they must never drift apart.
const CRYING_POSTURE = { 'head.y': -2.4, 'body.y': -1.8, 'head.z': 1.8 } as const

/**
 * Primary set (shirone ships motionStyle.preset = 'lively'). Family members
 * that share one face are separated on the body axes:
 *   joy family   — joyful leans in and opens, cheerful stays upright bright,
 *                  laughing rocks forward with the head thrown back;
 *   love family  — love leans in warmly, shy/embarrassed turn away and drop;
 *   angry/pout   — angry squares up leaning in, pout turns away sulking;
 *   calm/neutral — neutral has no stance, calm settles softly downward.
 *
 * EAR SCALE (2026-09-15): the ear channel's whole range is +/-1 (calibration
 * doc :41-42), but these stances were authored at +/-2..5 — i.e. 2-5x past the
 * stop. A pinned channel cannot express anything, and because beat accents are
 * ADDED to the stance, the +0.19..0.30 ear accent of every head primitive was
 * being swallowed whole by a saturated stance. Measured on the real app: the
 * resolved ear value sat at exactly 4.0 on 8 of 11 gesture peaks during a
 * 'happy' turn — a constant, not an accent. Stances are now <=0.55 so the beat
 * accent has room to read.
 */
const LIVELY_POSTURES: Readonly<Record<string, Posture>> = {
  angry: { 'head.y': -2.4, 'body.y': 2.4, 'head.z': -1.2, 'ear.left.forward': -0.24, 'ear.right.forward': -0.24 },
  calm: { 'head.y': -0.9, 'head.z': 0.5, 'body.y': 0.6 },
  cheerful: { 'body.y': 1.0, 'head.z': 1.2, 'head.y': 0.5 },
  cry: CRYING_POSTURE,
  crying: CRYING_POSTURE,
  embarrassed: { 'head.y': -2.6, 'head.x': -1.4, 'body.x': -1.2 },
  happy: { 'head.z': 1.3, 'body.x': 0.9, 'head.y': 0.7, 'ear.left.forward': 0.2, 'ear.right.forward': 0.2 },
  joyful: { 'head.z': 1.8, 'body.x': 1.3, 'head.y': 0.9, 'ear.left.forward': 0.24, 'ear.right.forward': 0.24 },
  laughing: { 'head.z': 2.2, 'body.y': 1.4 },
  love: { 'head.z': 1.5, 'body.x': 1.3 },
  playful: { 'head.z': 1.5, 'body.x': 1.0, 'head.y': 0.5, 'ear.left.forward': 0.24, 'ear.right.forward': 0.24 },
  pout: { 'head.z': -3.0, 'head.y': 1.2, 'body.x': -2.0 },
  sad: { 'head.y': -2.6, 'body.y': -2.0, 'head.z': 1.6 },
  shy: { 'head.y': -3.0, 'head.x': -1.6, 'body.x': -1.3, 'ear.left.forward': -0.16, 'ear.right.forward': -0.16 },
  sleepy: { 'head.y': -1.7 },
  smile: { 'head.z': 1.0, 'head.y': 0.5 },
  surprised: { 'head.y': 2.0, 'body.y': -1.3, 'ear.left.forward': 0.2, 'ear.right.forward': 0.2 },
  confused: { 'head.z': 2.0, 'head.y': -0.5, 'body.x': -0.6 },
  worried: { 'head.y': -1.3, 'head.z': 1.4 },
}

/** Soft set for the natural/calm/shy style presets: same body-language
 *  grammar at ~0.72 amplitude so moods read as texture, not pantomime. */
const NATURAL_POSTURES: Readonly<Record<string, Posture>> = scalePostures(LIVELY_POSTURES, 0.72)

export const POSTURE_SETS: Readonly<Record<PostureSetName, Readonly<Record<string, Posture>>>> = {
  lively: LIVELY_POSTURES,
  natural: NATURAL_POSTURES,
}

function scalePostures(
  source: Readonly<Record<string, Posture>>,
  factor: number,
): Record<string, Posture> {
  return Object.fromEntries(Object.entries(source).map(([emotion, posture]) => [
    emotion,
    Object.fromEntries(Object.entries(posture).map(([parameter, value]) => [
      parameter,
      Math.round(value * factor * 10) / 10,
    ])),
  ]))
}

/** Authored behavior beats, keyed by behavior name (greet/agree/...). Behaviors
 *  are actions rather than moods, so they keep their own namespace.
 *
 *  NOT a motion alias table: semanticMotionMap (profile) decides WHICH preset
 *  plays for a behavior; BEHAVIOR_BEATS feeds PerformanceDirector's beat
 *  scheduling — the TIMED primitive sequence used to complete/supplement LLM
 *  motion plans during speech. Two concerns, two tables. */
export const BEHAVIOR_BEATS: Readonly<Record<string, readonly MotionPrimitive[]>> = {
  // 2026-09-08 variety rewire (B): pools hold 4+ primitives so a segment
  // samples a SUBSET instead of replaying the full family every time;
  // tilt_right sat in 9/16 families (every turn read as the same set), so
  // several families now carry the mirrored/left variants. disagree and tilt
  // stay as-is — their single-direction shape is locked by the 09-07
  // coordination fix (同轴不翻转).
  greet: ['lean_forward', 'tilt_right', 'nod', 'sway'],
  agree: ['nod', 'lean_forward', 'sway', 'tilt_left'],
  // 2026-09-07 coordination fix: the old tilt_left → lean_back → tilt_right
  // flipped the head axis twice in ~4s (user report: 快速耸肩+歪头). A denial
  // is ONE directional family: turn away, then withdraw.
  disagree: ['tilt_left', 'lean_back'],
  think: ['look_left', 'tilt_left', 'breathe', 'lean_back'],
  laugh: ['lean_forward', 'sway', 'nod', 'tilt_left'],
  comfort: ['lean_forward', 'breathe', 'tilt_left', 'look_right'],
  wave: ['sway', 'lean_forward', 'tilt_left', 'nod'],
  nod: ['nod', 'lean_forward', 'sway'],
  // Same fix: 打量 is one tilt family, not a left-right whip.
  tilt: ['tilt_left', 'lean_forward'],
  shrug: ['shrug', 'lean_back', 'tilt_left'],
}

/**
 * Mirror twins share an axis — both in one plan would flip that axis
 * mid-segment (the 09-07 disagree/tilt lesson, see BEHAVIOR_BEATS above).
 * The choreography sampler excludes a candidate when its twin is already
 * picked for the same plan.
 */
export const MIRROR_BEAT: Readonly<Record<string, string>> = {
  tilt_left: 'tilt_right', tilt_right: 'tilt_left',
  look_left: 'look_right', look_right: 'look_left',
  lean_forward: 'lean_back', lean_back: 'lean_forward',
}

/**
 * Every emotion table carries BOTH twins of each LEFT/RIGHT pair
 * (2026-09-15). Because the sampler already refuses to put both twins in one
 * plan, carrying both only means different turns lean or glance different
 * ways — exactly what `playful` was hand-authored to do, now applied
 * everywhere.
 *
 * Why this matters: measured against the real LLM emotion mix, `pout` (51% of
 * segments), `happy` (19%) and `calm` (12%) each carried exactly ONE lateral
 * option — `look_left` for the gaze and `tilt_right`/`tilt_left` for the head —
 * so 82% of speech could only ever glance one way. Aggregated, 58.4% of speech
 * gestures leaned left; with the held stance on top (pout sulks at head.z -4.2
 * native, 30% of the calibrated tilt range, for half of all speech) the user
 * read the whole performance as "为什么总是往左".
 *
 * Only the lateral pairs are mirrored: `lean_forward`/`lean_back` is a PITCH
 * pair, and folding it in would just dilute each table's vertical vocabulary.
 */
function withLateralMirrors(
  beats: readonly MotionPrimitive[],
): readonly MotionPrimitive[] {
  const result = [...beats] as MotionPrimitive[]
  for (const primitive of beats) {
    // MIRROR_BEAT is typed as string->string (it is also read by the director's
    // sampler); every value in it is a real primitive.
    const twin = MIRROR_BEAT[primitive] as MotionPrimitive | undefined
    if (!twin || twin.startsWith('lean_')) continue
    if (!result.includes(twin)) result.push(twin)
  }
  return result
}

/** Co-speech beats per emotion, keyed by the LLM's emotion label. */
const EMOTION_BEATS: Readonly<Record<string, readonly MotionPrimitive[]>> = {
  neutral: withLateralMirrors(['lean_forward', 'tilt_left', 'nod', 'sway', 'look_right', 'shrug']),
  calm: withLateralMirrors(['breathe', 'tilt_right', 'lean_forward', 'sway', 'look_left']),
  happy: withLateralMirrors(['lean_forward', 'tilt_right', 'nod', 'sway', 'look_left']),
  playful: withLateralMirrors(['tilt_right', 'sway', 'nod', 'peek', 'tilt_left', 'lean_forward']),
  love: withLateralMirrors(['lean_forward', 'tilt_left', 'breathe', 'look_right', 'nod']),
  joyful: withLateralMirrors(['lean_forward', 'sway', 'nod', 'tilt_right', 'look_left']),
  cheerful: withLateralMirrors(['nod', 'sway', 'lean_forward', 'tilt_left', 'look_right']),
  surprised: withLateralMirrors(['lean_back', 'tilt_left', 'breathe', 'look_right', 'shrug']),
  shy: withLateralMirrors(['tilt_left', 'lean_back', 'breathe', 'look_left', 'nod']),
  embarrassed: withLateralMirrors(['tilt_right', 'lean_back', 'breathe', 'sway', 'look_right']),
  sad: withLateralMirrors(['breathe', 'lean_back', 'tilt_left', 'look_left']),
  cry: withLateralMirrors(['breathe', 'lean_back', 'tilt_left', 'look_right']),
  worried: withLateralMirrors(['lean_forward', 'tilt_right', 'breathe', 'look_left']),
  angry: withLateralMirrors(['lean_forward', 'nod', 'lean_back', 'tilt_left', 'breathe']),
  // 2026-09-15: `shrug` was referenced by no emotion table at all (only by
  // BEHAVIOR_BEATS.shrug, and the LLM never emits that behavior) — an authored
  // primitive sitting unreachable. pout is the production workhorse (~51% of
  // measured segments), where a sulky "whatever" shrug actually reads.
  pout: withLateralMirrors(['lean_back', 'tilt_right', 'breathe', 'look_left', 'sway', 'shrug']),
  confused: withLateralMirrors(['tilt_left', 'look_right', 'breathe', 'lean_back']),
}

/** Sustained stance for an emotion in the given set, or null when it has none. */
export function emotionPosture(
  emotion: string | undefined,
  preset: string = 'lively',
): Readonly<Record<string, number>> | null {
  const set = preset === 'lively' ? POSTURE_SETS.lively : POSTURE_SETS.natural
  return set[emotion ?? ''] ?? null
}

/** Co-speech beats for an emotion, when authored. */
export function emotionBeats(emotion: string): readonly MotionPrimitive[] | undefined {
  return EMOTION_BEATS[emotion]
}

/**
 * Idle-beat tinting: per-emotion multipliers over the idle action pick pool,
 * so a mood keeps performing while "just standing there". Multipliers, not
 * overrides — personality/VAD weights keep their vote (see weightedPick).
 * Labels are IdleActionScheduler's (accessory phrases included: playful
 * idles tease with the ears, angry ones flick the tail).
 */
export const IDLE_TINTS: Readonly<Record<string, Readonly<Record<string, number>>>> = {
  // joy family: lively, teasing
  joyful: { 'small-nod': 1.8, 'ear-flick': 2.2, 'tail-sweep': 1.8, 'sigh-sink': 0.2, 'look-back': 0.5 },
  cheerful: { 'small-nod': 1.6, 'ear-flick': 1.6, 'tail-sweep': 1.5, 'sigh-sink': 0.3 },
  laughing: { 'ear-flick': 2.0, 'tail-sweep': 2.2, 'big-tilt': 1.2, 'sigh-sink': 0.1 },
  happy: { 'small-nod': 1.4, 'tail-sweep': 1.3, 'sigh-sink': 0.4 },
  playful: { 'ear-flick': 2.6, 'tail-sweep': 1.6, 'big-tilt': 1.4, 'sigh-sink': 0.1 },
  // love family: soft, stolen glances
  love: { 'look-back': 2.2, 'look-around': 1.6, 'big-tilt': 0.5, 'ear-flick': 0.6 },
  shy: { 'look-back': 2.4, 'slow-blink': 1.8, 'look-around': 1.2, 'ear-flick': 0.4, 'big-tilt': 0.4 },
  embarrassed: { 'look-back': 2.0, 'slow-blink': 1.6, 'ear-flick': 0.5 },
  // angry family: tension, no softness
  angry: { 'ear-flick': 1.8, 'tail-sweep': 1.7, 'look-around': 0.4, 'sigh-sink': 0.2, 'look-back': 0.3 },
  pout: { 'look-back': 1.8, 'slow-blink': 1.5, 'look-around': 0.6, 'small-nod': 0.3 },
  // sad family: sinking
  sad: { 'sigh-sink': 2.4, 'look-back': 1.4, 'micro-stretch': 0.3, 'ear-flick': 0.2, 'big-tilt': 0.2 },
  cry: { 'sigh-sink': 2.6, 'slow-blink': 1.4, 'ear-flick': 0.2, 'micro-stretch': 0.2 },
  worried: { 'sigh-sink': 1.6, 'look-back': 1.8, 'tail-sweep': 0.4 },
  // surprise resolves quickly; curious idles while it lasts
  surprised: { 'small-nod': 1.2, 'ear-flick': 1.6, 'look-around': 0.6 },
  confused: { 'look-back': 1.8, 'head-tilt': 1.8, 'sigh-sink': 0.5 },
  calm: { 'slow-blink': 1.6, 'micro-stretch': 1.4, 'look-around': 1.2, 'big-tilt': 0.4 },
  sleepy: { 'slow-blink': 2.2, 'sigh-sink': 1.5, 'micro-stretch': 0.5, 'ear-flick': 0.2 },
}
