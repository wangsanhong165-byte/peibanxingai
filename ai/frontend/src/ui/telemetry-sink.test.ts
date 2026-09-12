// The telemetry sink is the consumer that never existed: 6 emitters, 0
// subscribers. These tests pin the properties that make it useful rather than
// merely present — that it captures BOTH streams, that expression fallbacks keep
// their `reason`, that it is bounded, and that install() is idempotent (double
// subscription would duplicate every row).
import assert from 'node:assert/strict'
import test from 'node:test'

import { eventBus } from '../core/event-bus.ts'
import { TelemetrySink } from './telemetry-sink.ts'

function freshSink(): TelemetrySink {
  const sink = new TelemetrySink()
  sink.install()
  return sink
}

test('captures character:runtime-telemetry emissions', () => {
  const sink = freshSink()
  eventBus.emit('character:runtime-telemetry', {
    type: 'intent.received',
    turnId: 'turn-1',
    metadata: { emotion: 'pout>happy', behavior: 'speak', attention: 'user' },
  })
  const rows = sink.snapshot()
  assert.equal(rows.length, 1)
  assert.equal(rows[0]!.stream, 'character')
  assert.equal(rows[0]!.type, 'intent.received')
  assert.equal(rows[0]!.turnId, 'turn-1')
  sink.uninstall()
})

test('an expression fallback keeps the reason — the whole point', () => {
  const sink = freshSink()
  eventBus.emit('character:runtime-telemetry', {
    type: 'expression.fallback',
    turnId: 'turn-2',
    metadata: { requested: '心心眼', resolved: 'neutral', reason: 'not_in_model_presets', model: 'shirone' },
  })
  const fallbacks = sink.expressionFallbacks()
  assert.equal(fallbacks.length, 1)
  assert.equal(fallbacks[0]!.metadata?.reason, 'not_in_model_presets')
  const line = sink.lines()[0]!
  for (const fragment of ['expression.fallback', 'turn=turn-2', 'reason=not_in_model_presets', 'model=shirone']) {
    assert.ok(line.includes(fragment), `line missing ${fragment}: ${line}`)
  }
  sink.uninstall()
})

test('captures the backend telemetry relay (runtime:telemetry.batch)', () => {
  const sink = freshSink()
  eventBus.emit('runtime:telemetry.batch', {
    events: [
      { name: 'turn.completed', timestamp: 1, data: { turnId: 'turn-3' } },
      { name: 'turn.failed', timestamp: 2, data: { code: 'tts.unavailable' } },
      { name: 'ignored', timestamp: 3, data: 'not-an-object' },
    ],
  })
  const rows = sink.snapshot()
  assert.equal(rows.length, 3, 'one row per contained event, including the scalar one')
  assert.equal(rows[0]!.stream, 'batch')
  assert.deepEqual(
    rows.map((row) => row.type),
    ['turn.completed', 'turn.failed', 'ignored'],
  )
  assert.equal(rows[2]!.metadata, undefined, 'scalar data must not be cast to an object')
  sink.uninstall()
})

test('the ring buffer is bounded and drops the oldest rows', () => {
  const sink = freshSink()
  for (let index = 0; index < 450; index += 1) {
    eventBus.emit('character:runtime-telemetry', { type: `t${index}` })
  }
  const rows = sink.snapshot()
  assert.equal(rows.length, 400)
  assert.equal(rows[0]!.type, 't50', 'oldest rows must be dropped first')
  assert.equal(rows.at(-1)!.type, 't449')
  sink.uninstall()
})

test('uninstall detaches; a second install would double-count', () => {
  const sink = freshSink()
  sink.install() // must be a no-op
  eventBus.emit('character:runtime-telemetry', { type: 'x' })
  assert.equal(sink.snapshot().length, 1, 'install() is not idempotent → duplicate rows')

  sink.uninstall()
  eventBus.emit('character:runtime-telemetry', { type: 'y' })
  assert.equal(sink.snapshot().length, 1, 'uninstall must stop capture')
  assert.equal(sink.byType()['character:x'], 1)
})

test('clear empties the buffer without detaching', () => {
  const sink = freshSink()
  eventBus.emit('character:runtime-telemetry', { type: 'x' })
  sink.clear()
  assert.equal(sink.snapshot().length, 0)
  eventBus.emit('character:runtime-telemetry', { type: 'y' })
  assert.equal(sink.snapshot().length, 1, 'clear must not detach the subscription')
  sink.uninstall()
})
