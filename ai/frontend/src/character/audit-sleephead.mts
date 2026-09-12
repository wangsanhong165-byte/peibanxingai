
import { runScenario } from './performance-pipeline-harness.ts'

const r = runScenario({ durationSeconds: 300 })
const s = r.series

function profile(from: number, to: number, tag: string) {
  let hxMin = 99, hxMax = -99
  let steps = 0
  for (let i = Math.floor(from * 60); i < Math.floor(to * 60); i++) {
    const hx = s[i].values['head.x'] ?? 0
    hxMin = Math.min(hxMin, hx); hxMax = Math.max(hxMax, hx)
    if (i > Math.floor(from * 60)) {
      const d = Math.abs(hx - (s[i-1].values['head.x'] ?? 0))
      if (d > 0.05) steps++
    }
  }
  console.log(`${tag}: head.x 范围 [${hxMin.toFixed(2)}, ${hxMax.toFixed(2)}] 跨度 ${(hxMax-hxMin).toFixed(2)} | 快移帧 ${steps}`)
}

profile(30, 90, '清醒期(30-90s)  ')
profile(240, 300, '深睡期(240-300s)')

const at = (t: number) => s[Math.min(s.length - 1, Math.floor(t * 60))].values
console.log('睡姿@290s: head.y', (at(290)['head.y'] ?? 0).toFixed(2), '|head.z|', Math.abs(at(290)['head.z'] ?? 0).toFixed(2), '|eye.x|', Math.abs(at(290)['eye.x'] ?? 0).toFixed(3))
let minY = 0
for (const sample of s) { const y = sample.values['body.y'] ?? 0; if (y < minY) minY = y }
console.log('bodyY min:', minY.toFixed(3), minY > -0.9 ? '前倾线保持' : 'FAIL')
