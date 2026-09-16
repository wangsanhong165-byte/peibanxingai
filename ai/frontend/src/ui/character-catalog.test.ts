import assert from 'node:assert/strict'
import test from 'node:test'

import {
  buildCharacterPayload,
  buildCharacterUpdatePayload,
  buildVoicePayload,
  readCharacterCatalog,
  readCharacterDetail,
  readModelCatalog,
  readVoiceCatalog,
} from './character-catalog.ts'

test('builds a thin reference character payload with model and voice ids', () => {
  assert.deepEqual(buildCharacterPayload({
    id: ' Lantern ', name: 'Lantern', persona: 'A concise persona.',
    replyLanguage: 'zh', speechLanguage: '', modelId: 'Design_genius_White', voiceId: 'monika',
  }), {
    id: 'lantern', name: 'Lantern', persona: 'A concise persona.', reply_language: 'zh',
    speech_language: '', model_id: 'Design_genius_White', voice_id: 'monika',
  })
})

test('carries an explicit spoken language through create and update payloads', () => {
  // A voice trained on Japanese: the character reads Chinese and speaks Japanese.
  assert.deepEqual(buildCharacterPayload({
    id: 'lantern', name: 'Lantern', persona: 'persona',
    replyLanguage: 'zh', speechLanguage: 'ja', modelId: 'shirone', voiceId: 'qiong',
  }), {
    id: 'lantern', name: 'Lantern', persona: 'persona', reply_language: 'zh',
    speech_language: 'ja', model_id: 'shirone', voice_id: 'qiong',
  })
  assert.deepEqual(buildCharacterUpdatePayload({
    id: 'lantern', name: 'Lantern', persona: 'persona',
    replyLanguage: 'zh', speechLanguage: 'ja', modelId: 'shirone', voiceId: 'qiong',
  }, true), {
    name: 'Lantern', persona: 'persona', reply_language: 'zh', speech_language: 'ja',
    model_id: 'shirone', voice_id: 'qiong',
  })
})

test('builds a voice pack payload without mixing reply and reference languages', () => {
  assert.deepEqual(buildVoicePayload({
    id: ' Monika ', name: 'Monika', promptLanguage: 'en', promptText: 'reference',
    referenceAudio: 'C:/assets/reference.wav', t2sModel: 'C:/assets/voice.ckpt',
    vitsModel: 'C:/assets/voice.pth', referenceOnly: false,
  }), {
    id: 'monika', name: 'Monika', prompt_text: 'reference', prompt_lang: 'en',
    reference_audio: 'C:/assets/reference.wav', t2s_model: 'C:/assets/voice.ckpt',
    vits_model: 'C:/assets/voice.pth', reference_only: false,
  })
})

test('reference_only asks the backend to point at the weights instead of copying them', () => {
  const payload = buildVoicePayload({
    id: 'qiong', name: '穹妹', promptLanguage: 'ja', promptText: 'reference',
    referenceAudio: 'C:/engine/ref.wav', t2sModel: 'C:/engine/voice.ckpt',
    vitsModel: 'C:/engine/voice.pth', referenceOnly: true,
  })
  assert.equal(payload.reference_only, true)
})

test('reads only valid dynamic character descriptors from management data', () => {
  assert.deepEqual(readCharacterCatalog({
    active_character_id: 'lantern',
    characters: [
      { id: 'lantern', name: 'Lantern', reply_language: 'zh', live2d_model: 'lantern', voice_configured: true },
      { name: 'broken' },
    ],
  }), {
    activeCharacterId: 'lantern',
    characters: [
      { id: 'lantern', name: 'Lantern', replyLanguage: 'zh', speechLanguage: '', live2dModel: 'lantern', voiceConfigured: true },
    ],
  })
})

test('reads voice descriptors and drops malformed entries', () => {
  assert.deepEqual(readVoiceCatalog({
    voices: [
      { id: 'monika', name: 'Monika', prompt_text: 'reference', prompt_lang: 'en', configured: true },
      { name: 'broken' },
    ],
  }), [
    { id: 'monika', name: 'Monika', promptText: 'reference', promptLang: 'en', configured: true },
  ])
})

test('reads model descriptors with registration state', () => {
  assert.deepEqual(readModelCatalog({
    models: [
      { id: 'Design_genius_White', has_model3: true, profile: true },
      { id: 'new_model', has_model3: true, profile: false },
    ],
  }), [
    { id: 'Design_genius_White', hasModel3: true, profile: true },
    { id: 'new_model', hasModel3: true, profile: false },
  ])
})

test('round-trips structured personality separately from the legacy persona text', () => {
  const personalityProfile = {
    values: ['诚实'], motivations: ['长期陪伴'],
    speechStyle: { tone: ['自然'], habits: [], avoid: ['描述未发生的动作'] },
    selfPreferences: { likes: ['夜晚'], dislikes: [] },
    relationshipStyle: { new: '友好克制', familiar: '', close: '坦率' },
    boundaries: ['不越界'],
  }
  assert.deepEqual(buildCharacterPayload({
    id: 'alice', name: 'Alice', persona: 'legacy persona', personalityProfile,
    replyLanguage: 'zh', speechLanguage: '', modelId: 'shirone', voiceId: 'alice',
  }), {
    id: 'alice', name: 'Alice', persona: 'legacy persona',
    personality_profile: {
      values: ['诚实'], motivations: ['长期陪伴'],
      speech_style: { tone: ['自然'], habits: [], avoid: ['描述未发生的动作'] },
      self_preferences: { likes: ['夜晚'], dislikes: [] },
      relationship_style: { new: '友好克制', familiar: '', close: '坦率' },
      boundaries: ['不越界'],
    },
    reply_language: 'zh', speech_language: '', model_id: 'shirone', voice_id: 'alice',
  })

  const detail = readCharacterDetail({ character: {
    id: 'alice', name: 'Alice', persona: 'legacy persona', personality_profile: {
      values: ['诚实'], speech_style: { tone: ['自然'] },
    },
  } })
  assert.deepEqual(detail.personalityProfile.values, ['诚实'])
  assert.deepEqual(detail.personalityProfile.speechStyle.tone, ['自然'])
  assert.deepEqual(detail.personalityProfile.boundaries, [])
})

test('reads editable character detail without exposing the raw character card', () => {
  assert.deepEqual(readCharacterDetail({
    character: {
      id: 'lantern', name: 'Lantern', persona: 'A concise persona.',
      reply_language: 'zh', model_id: 'Design_genius_White', voice_id: 'monika',
      voice_name: 'Monika', resource_mode: 'reference',
      resource_references_editable: true, persona_override_active: true,
      live2d_model: 'Design_genius_White', voice_configured: true,
    },
  }), {
    id: 'lantern', name: 'Lantern', persona: 'A concise persona.',
    personalityProfile: {
      values: [], motivations: [],
      speechStyle: { tone: [], habits: [], avoid: [] },
      selfPreferences: { likes: [], dislikes: [] },
      relationshipStyle: { new: '', familiar: '', close: '' },
      boundaries: [],
    },
    replyLanguage: 'zh', speechLanguage: '', modelId: 'Design_genius_White', voiceId: 'monika',
    voiceName: 'Monika', resourceMode: 'reference',
    resourceReferencesEditable: true, personaOverrideActive: true,
    live2dModel: 'Design_genius_White', voiceConfigured: true,
  })
})

test('builds a reference-character update without a mutable character id', () => {
  assert.deepEqual(buildCharacterUpdatePayload({
    id: 'lantern', name: 'Lantern Prime', persona: 'Updated persona.',
    replyLanguage: 'ja', speechLanguage: '', modelId: 'new-model', voiceId: 'new-voice',
  }, true), {
    name: 'Lantern Prime', persona: 'Updated persona.', reply_language: 'ja',
    speech_language: '', model_id: 'new-model', voice_id: 'new-voice',
  })
})

test('omits locked embedded resources from a character update', () => {
  assert.deepEqual(buildCharacterUpdatePayload({
    id: 'lantern', name: 'Lantern Prime', persona: 'Updated persona.',
    replyLanguage: 'ja', speechLanguage: '', modelId: 'embedded-model', voiceId: '',
  }, false), {
    name: 'Lantern Prime', persona: 'Updated persona.', reply_language: 'ja',
    speech_language: '',
  })
})
