import type { VADVector } from './VADState'

export interface FACSState {
  browInnerUp: number
  browOuterUp: number
  eyeBlinkL: number
  eyeBlinkR: number
  eyeSquint: number
  mouthSmile: number
  mouthPucker: number
  gazeX: number
  gazeY: number
  headX: number
  headY: number
  headZ: number
  bodyX: number
  bodyY: number
}

export type PartialFACSState = Partial<FACSState>

export function facsFromVAD(vad: VADVector): PartialFACSState {
  const positive = Math.max(0, vad.valence)
  const negative = Math.max(0, -vad.valence)
  const active = Math.max(0, vad.arousal)
  const calm = Math.max(0, -vad.arousal)
  const dominant = Math.max(0, vad.dominance)
  const withdrawn = Math.max(0, -vad.dominance)
  return {
    browInnerUp: negative * 0.24 + withdrawn * 0.12,
    browOuterUp: active * 0.22 + positive * 0.1,
    eyeSquint: positive * 0.16 + dominant * 0.08,
    mouthSmile: positive * 0.36,
    mouthPucker: withdrawn * 0.08,
    gazeY: withdrawn * -0.05 + dominant * 0.025,
    headY: dominant * 0.55 - withdrawn * 0.72 - negative * 0.24,
    headZ: withdrawn * 0.42,
    bodyY: dominant * 0.5 - withdrawn * 0.72 - calm * 0.2,
    bodyX: active * 0.18,
  }
}

/**
 * Convert the model-independent FACS state into the small logical face
 * vocabulary exposed by avatar profiles. Values are deliberately subtle:
 * authored expressions still own the pose, while this layer supplies the
 * continuous life signal between discrete intents.
 */
export function logicalFaceFromFACS(facs: PartialFACSState): Record<string, number> {
  const browInner = facs.browInnerUp ?? 0
  const browOuter = facs.browOuterUp ?? 0
  const squint = Math.max(0, facs.eyeSquint ?? 0)
  const smile = facs.mouthSmile ?? 0
  const pucker = facs.mouthPucker ?? 0
  const brow = clamp(browInner * 0.72 + browOuter * 0.28, -1, 1)

  return {
    'brow.left.y': brow,
    'brow.right.y': brow,
    'eye.left.smile': clamp(squint, 0, 1),
    'eye.right.smile': clamp(squint, 0, 1),
    'mouth.form': clamp(smile - pucker, -1, 1),
  }
}

export function neutralFACS(): FACSState {
  return {
    browInnerUp: 0, browOuterUp: 0,
    eyeBlinkL: 0, eyeBlinkR: 0, eyeSquint: 0,
    mouthSmile: 0, mouthPucker: 0,
    gazeX: 0, gazeY: 0,
    headX: 0, headY: 0, headZ: 0,
    bodyX: 0, bodyY: 0,
  }
}


function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value))
}
