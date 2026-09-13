import assert from 'node:assert/strict'
import test from 'node:test'

import { HISTORY_TITLE_MAX, normalizeHistoryTitle } from './history-command.ts'

test('a typed name is collapsed to a single line of plain text', () => {
  assert.equal(normalizeHistoryTitle('  深夜   调试   Live2D  '), '深夜 调试 Live2D')
})

test('newlines and tabs in a pasted name do not break the row layout', () => {
  assert.equal(normalizeHistoryTitle('第一行\n第二行\t第三行'), '第一行 第二行 第三行')
})

test('an empty or missing name means "no name" for both sides', () => {
  // '' is what the panel uses to fall back to the snippet, and what the backend treats as
  // "clear the stored title" — one value, two meanings that stay in sync.
  for (const value of ['', '   ', '\n', null, undefined]) {
    assert.equal(normalizeHistoryTitle(value), '')
  }
})

test('the name is capped at the backend contract length', () => {
  assert.equal(normalizeHistoryTitle('名'.repeat(500)).length, HISTORY_TITLE_MAX)
})

test('non-string input does not throw', () => {
  assert.equal(normalizeHistoryTitle(42), '42')
})
