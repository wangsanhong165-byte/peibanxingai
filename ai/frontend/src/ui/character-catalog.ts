export type CharacterDescriptor = {
  id: string
  name: string
  replyLanguage: string
  /** '' means "the voice pack decides" — see the spoken-language rule. */
  speechLanguage: string
  live2dModel: string
  voiceConfigured: boolean
}

export type CharacterForm = {
  id: string
  name: string
  persona: string
  replyLanguage: string
  speechLanguage: string
  modelId: string
  voiceId: string
  personalityProfile?: PersonalityProfile
}

export type PersonalityProfile = {
  values: string[]
  motivations: string[]
  speechStyle: { tone: string[]; habits: string[]; avoid: string[] }
  selfPreferences: { likes: string[]; dislikes: string[] }
  relationshipStyle: { new: string; familiar: string; close: string }
  boundaries: string[]
}

export type CharacterDetail = CharacterDescriptor & {
  persona: string
  personalityProfile: PersonalityProfile
  modelId: string
  voiceId: string
  voiceName: string
  resourceMode: 'reference' | 'embedded'
  resourceReferencesEditable: boolean
  personaOverrideActive: boolean
}

export type VoiceDescriptor = {
  id: string
  name: string
  promptText: string
  promptLang: string
  configured: boolean
  /**
   * Present only for packs that declare per-emotion references. `rejected` appears
   * only when an entry was dropped — a missing clip silently fell back to the pack's
   * default reference before, so the emotion just sounded wrong with nothing to see.
   */
  emotionRefs?: { declared: number; usable: number; rejected?: Record<string, string> }
}

function readEmotionRefs(raw: unknown): VoiceDescriptor['emotionRefs'] {
  if (!raw || typeof raw !== 'object') return undefined
  const value = raw as Record<string, unknown>
  const declared = typeof value.declared === 'number' ? value.declared : 0
  if (!declared) return undefined
  const usable = typeof value.usable === 'number' ? value.usable : 0
  const rejected =
    value.rejected && typeof value.rejected === 'object'
      ? Object.fromEntries(
          Object.entries(value.rejected as Record<string, unknown>).map(([k, v]) => [k, String(v)]),
        )
      : undefined
  return { declared, usable, ...(rejected ? { rejected } : {}) }
}

export type VoiceForm = {
  id: string
  name: string
  promptLanguage: string
  promptText: string
  referenceAudio: string
  t2sModel: string
  vitsModel: string
  /**
   * Store the weights as `@engine/...` instead of copying them into the pack. The
   * engine's asset root is their native home and the engine's own picker scans it,
   * so the copy is ~313 MB per voice that buys nothing. The reference audio is
   * always copied — it is the app's asset and the engine never reads it from disk.
   */
  referenceOnly: boolean
}

export type ModelDescriptor = {
  id: string
  hasModel3: boolean
  profile: boolean
}

export function emptyPersonalityProfile(): PersonalityProfile {
  return {
    values: [], motivations: [],
    speechStyle: { tone: [], habits: [], avoid: [] },
    selfPreferences: { likes: [], dislikes: [] },
    relationshipStyle: { new: '', familiar: '', close: '' },
    boundaries: [],
  }
}

function strings(value: unknown): string[] {
  return Array.isArray(value)
    ? value.map(item => String(item).trim()).filter(Boolean)
    : []
}

function readPersonalityProfile(value: unknown): PersonalityProfile {
  const raw = value && typeof value === 'object' ? value as Record<string, unknown> : {}
  const speech = raw.speech_style && typeof raw.speech_style === 'object'
    ? raw.speech_style as Record<string, unknown> : {}
  const preferences = raw.self_preferences && typeof raw.self_preferences === 'object'
    ? raw.self_preferences as Record<string, unknown> : {}
  const relationship = raw.relationship_style && typeof raw.relationship_style === 'object'
    ? raw.relationship_style as Record<string, unknown> : {}
  return {
    values: strings(raw.values), motivations: strings(raw.motivations),
    speechStyle: {
      tone: strings(speech.tone), habits: strings(speech.habits), avoid: strings(speech.avoid),
    },
    selfPreferences: {
      likes: strings(preferences.likes), dislikes: strings(preferences.dislikes),
    },
    relationshipStyle: {
      new: String(relationship.new || ''), familiar: String(relationship.familiar || ''),
      close: String(relationship.close || ''),
    },
    boundaries: strings(raw.boundaries),
  }
}

function writePersonalityProfile(profile: PersonalityProfile) {
  return {
    values: profile.values,
    motivations: profile.motivations,
    speech_style: profile.speechStyle,
    self_preferences: profile.selfPreferences,
    relationship_style: profile.relationshipStyle,
    boundaries: profile.boundaries,
  }
}

export function buildCharacterPayload(form: CharacterForm) {
  return {
    id: form.id.trim().toLowerCase(),
    name: form.name.trim(),
    persona: form.persona.trim(),
    reply_language: form.replyLanguage,
    speech_language: form.speechLanguage,
    model_id: form.modelId,
    voice_id: form.voiceId,
    ...(form.personalityProfile
      ? { personality_profile: writePersonalityProfile(form.personalityProfile) }
      : {}),
  }
}

export function buildCharacterUpdatePayload(
  form: CharacterForm,
  resourceReferencesEditable: boolean,
) {
  const payload: Record<string, unknown> = {
    name: form.name.trim(),
    persona: form.persona.trim(),
    reply_language: form.replyLanguage,
    speech_language: form.speechLanguage,
  }
  if (resourceReferencesEditable) {
    payload.model_id = form.modelId
    payload.voice_id = form.voiceId
  }
  if (form.personalityProfile) {
    payload.personality_profile = writePersonalityProfile(form.personalityProfile)
  }
  return payload
}

export function buildVoicePayload(form: VoiceForm) {
  return {
    id: form.id.trim().toLowerCase(),
    name: form.name.trim(),
    prompt_text: form.promptText.trim(),
    prompt_lang: form.promptLanguage,
    reference_audio: form.referenceAudio.trim(),
    t2s_model: form.t2sModel.trim(),
    vits_model: form.vitsModel.trim(),
    reference_only: form.referenceOnly,
  }
}

export function readCharacterCatalog(raw: Record<string, unknown>): {
  activeCharacterId: string
  characters: CharacterDescriptor[]
} {
  const items = Array.isArray(raw.characters) ? raw.characters : []
  const characters = items.flatMap(item => {
    if (!item || typeof item !== 'object') return []
    const value = item as Record<string, unknown>
    if (typeof value.id !== 'string' || typeof value.name !== 'string') return []
    return [{
      id: value.id,
      name: value.name,
      replyLanguage: String(value.reply_language || 'en'),
      speechLanguage: String(value.speech_language || ''),
      live2dModel: String(value.live2d_model || ''),
      voiceConfigured: value.voice_configured === true,
    }]
  })
  return {
    activeCharacterId: String(raw.active_character_id || ''),
    characters,
  }
}

export function readCharacterDetail(raw: Record<string, unknown>): CharacterDetail {
  const nested = raw.character
  if (!nested || typeof nested !== 'object') {
    throw new Error('角色详情响应无效')
  }
  const value = nested as Record<string, unknown>
  if (typeof value.id !== 'string' || typeof value.name !== 'string') {
    throw new Error('角色详情缺少 ID 或名称')
  }
  const resourceMode = value.resource_mode === 'reference' ? 'reference' : 'embedded'
  return {
    id: value.id,
    name: value.name,
    persona: String(value.persona || ''),
    personalityProfile: readPersonalityProfile(value.personality_profile),
    replyLanguage: String(value.reply_language || 'en'),
    speechLanguage: String(value.speech_language || ''),
    modelId: String(value.model_id || value.live2d_model || ''),
    voiceId: String(value.voice_id || ''),
    voiceName: String(value.voice_name || value.voice_id || ''),
    resourceMode,
    resourceReferencesEditable: value.resource_references_editable === true,
    personaOverrideActive: value.persona_override_active === true,
    live2dModel: String(value.live2d_model || value.model_id || ''),
    voiceConfigured: value.voice_configured === true,
  }
}

export function readVoiceCatalog(raw: Record<string, unknown>): VoiceDescriptor[] {
  const items = Array.isArray(raw.voices) ? raw.voices : []
  return items.flatMap(item => {
    if (!item || typeof item !== 'object') return []
    const value = item as Record<string, unknown>
    if (typeof value.id !== 'string') return []
    return [{
      id: value.id,
      name: String(value.name || value.id),
      promptText: String(value.prompt_text || ''),
      promptLang: String(value.prompt_lang || 'en'),
      configured: value.configured === true,
      ...(readEmotionRefs(value.emotion_refs)
        ? { emotionRefs: readEmotionRefs(value.emotion_refs) }
        : {}),
    }]
  })
}

export function readModelCatalog(raw: Record<string, unknown>): ModelDescriptor[] {
  const items = Array.isArray(raw.models) ? raw.models : []
  return items.flatMap(item => {
    if (!item || typeof item !== 'object') return []
    const value = item as Record<string, unknown>
    if (typeof value.id !== 'string') return []
    return [{
      id: value.id,
      hasModel3: value.has_model3 === true,
      profile: value.profile === true,
    }]
  })
}
