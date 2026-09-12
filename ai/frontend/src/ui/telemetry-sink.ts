// A consumer for the two telemetry streams that had NONE.
//
// Measured 2026-09-12: `character:runtime-telemetry` had **6 emitters and 0
// subscribers** (controllers.ts ×4, adapter.ts, DesktopSessionProvider.tsx), and
// `runtime:telemetry.batch` — the backend's telemetry relayed by adapter.ts:303 —
// also had 0. So `expression.fallback` events, which carry the answer to "why
// didn't that expression apply?" (`metadata.reason`, `requested` → `resolved`,
// `model`), were emitted into the void.
//
// This module is the missing consumer: a bounded ring buffer plus query helpers,
// deliberately UI-free so it is testable and so nobody has to open a panel to use
// it. `installTelemetrySink()` also exposes the sink on `window` for devtools
// (`__personalityTelemetry.snapshot()`), because the running app is the only place
// the frontend-side facts exist.
import { eventBus } from '../core/event-bus.ts'

export type TelemetryStream = 'character' | 'batch'

export interface TelemetryRow {
  /** ms epoch when the sink saw it */
  at: number
  stream: TelemetryStream
  type: string
  turnId?: string
  durationMs?: number
  metadata?: Record<string, unknown>
}

const MAX_ROWS = 400

function summarizeMeta(metadata: Record<string, unknown> | undefined): string {
  if (!metadata) return ''
  const interesting = ['reason', 'requested', 'resolved', 'model', 'emotion', 'behavior', 'attention']
  const parts: string[] = []
  for (const key of interesting) {
    const value = metadata[key]
    if (value === undefined || value === null || value === '') continue
    parts.push(`${key}=${String(value)}`)
  }
  return parts.join(' ')
}

export class TelemetrySink {
  private rows: TelemetryRow[] = []
  private detach: Array<() => void> = []
  private installed = false

  install(): void {
    if (this.installed) return
    this.installed = true
    this.detach.push(eventBus.on('character:runtime-telemetry', (payload) => {
      this.push({
        at: Date.now(),
        stream: 'character',
        type: payload.type,
        turnId: payload.turnId,
        durationMs: payload.durationMs,
        metadata: payload.metadata,
      })
    }))
    this.detach.push(eventBus.on('runtime:telemetry.batch', (payload) => {
      for (const entry of payload.events ?? []) {
        if (!entry || typeof entry !== 'object') continue
        const event = entry as { name?: unknown; data?: unknown }
        this.push({
          at: Date.now(),
          stream: 'batch',
          type: String(event.name ?? 'unknown'),
          metadata: (event.data && typeof event.data === 'object')
            ? event.data as Record<string, unknown>
            : undefined,
        })
      }
    }))
  }

  uninstall(): void {
    for (const off of this.detach) off()
    this.detach = []
    this.installed = false
  }

  clear(): void {
    this.rows = []
  }

  snapshot(): readonly TelemetryRow[] {
    return this.rows
  }

  /** Newest-first, one line per row, for a log panel or a console dump. */
  lines(limit = 50): string[] {
    return this.rows.slice(-limit).reverse().map((row) => {
      const meta = summarizeMeta(row.metadata)
      const turn = row.turnId ? ` turn=${row.turnId}` : ''
      const duration = row.durationMs === undefined ? '' : ` ${Math.round(row.durationMs)}ms`
      return `[${row.stream}] ${row.type}${turn}${duration}${meta ? ' ' + meta : ''}`
    })
  }

  /** The question this whole module exists to answer. */
  expressionFallbacks(): TelemetryRow[] {
    return this.rows.filter(
      (row) => row.type === 'expression.fallback' || row.type === 'expression.fallback.applied',
    )
  }

  byType(): Record<string, number> {
    const counts: Record<string, number> = {}
    for (const row of this.rows) {
      const key = `${row.stream}:${row.type}`
      counts[key] = (counts[key] ?? 0) + 1
    }
    return counts
  }

  private push(row: TelemetryRow): void {
    this.rows.push(row)
    if (this.rows.length > MAX_ROWS) this.rows.splice(0, this.rows.length - MAX_ROWS)
  }
}

let singleton: TelemetrySink | null = null

/** Install once at startup (main.tsx) and hand the sink to devtools. */
export function installTelemetrySink(): TelemetrySink {
  if (singleton) return singleton
  singleton = new TelemetrySink()
  singleton.install()
  if (typeof window !== 'undefined') {
    ;(window as unknown as { __personalityTelemetry?: TelemetrySink }).__personalityTelemetry = singleton
  }
  return singleton
}

export function getTelemetrySink(): TelemetrySink | null {
  return singleton
}
