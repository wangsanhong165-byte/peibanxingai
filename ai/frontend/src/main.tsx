import { createRoot, type Container } from 'react-dom/client'

import { installTelemetrySink } from './ui/telemetry-sink'

// The two frontend telemetry streams had emitters but NO consumer (measured
// 2026-09-12: `character:runtime-telemetry` 6 emitters / 0 subscribers, and
// `runtime:telemetry.batch` 0 as well). `expression.fallback` carries the answer
// to "why didn't that expression apply?" (`metadata.reason`) and it was being
// emitted into the void. Install before render so nothing early is missed;
// query it from devtools with `__personalityTelemetry.snapshot()`.
installTelemetrySink()

const rootEl = document.getElementById('root')
if (!rootEl) throw new Error('Root element not found')

// Dynamic import to make the App the main chunk
async function main() {
  const { default: App } = await import('./App')
  createRoot(rootEl as Container).render(<App />)
}

main()
