# Live2D「真机不生动」优化计划

- 日期：**2026-09-12**｜作者：DSH 会话（deepseek-flash）
- 状态：**待用户批准。本文件只是计划，未改动任何代码或配置。**
- 问题（用户原话）：*"之前 zcode 可以用探针进行一段很不错的 live2d 表演，但当我真正实际测试的时候 live2d 表现的很不好，动作很不生动"*
- 前置阅读：`docs/live2d-axis-visibility-calibration-2026-09-08.md`、`docs/performance-visual-review-queue.md`、`C:\Users\LENOVO\.zcode\cli\memories\projects\ai-3787455412b19f85\memory\`（尤其 `live2d-layer-review-2026-09-09.md`、`neuro-liveliness-benchmark.md`、`diagnostics-ground-truth-paths.md`）

---

## 0. 一页结论

真实使用账本（`data/runtime/turns.db` → `turn_traces`，最近 200 条，其中 **177 个完整轮次 / 285 个语音段**）：

| 指标 | 实测值 | 含义 |
|---|---|---|
| **空演率（段级无 motionPlan）** | **73.7%**（仅 26.3% 段带 plan） | 大多数语音段连"动作计划"都没有 |
| 有非 `speak` 行为的轮次 | **65/177 = 37%** | 63% 的轮次只有"说话"，没有具名动作 |
| behavior 分布 | speak 207 / disagree 26 / greet 14 / agree 9 / comfort 8 / laugh 7 / shrug 5 / tilt 5 / wave 2 / nod 2 | 具名动作是少数 |
| emotion 分布 | **pout 82 / playful 68 / happy 60** = 74%；neutral 33、calm 28；sad 2、surprised 6、shy 4、joyful 1、love 1 | 情绪高度同质，负面/强烈情绪几乎不出现 |
| intensity | 中位 **0.500**，均值 0.503，min 0.2 / max 0.8 | **LLM 几乎恒定输出 0.5** |
| energy | 恰 **0.5 占 142/285 = 50%**，均值 0.514 | 同上 |
| 语段时长 | 中位 **6.66s**，p90 10.8s | 每 6.7 秒才可能有一次动作机会 |

再叠加两条已核实的机制：

1. **有 plan 的那 26.3% 也到不了前端**：`app/runtime/character_intent.py:126` 明确写着 motion_plan **故意不从 LLM 段解析**，`app/transport/emitter.py:99` 投影时又 `key != "motionPlan"` 显式排除，`:119-120` 的回填条件是 `intent.motion_plan is not None`（永假）。→ 前端 `runtime:character.intent` 的 motionPlan **恒 null**，前端编舞 100% 走本地配方。（前一位 agent 2026-09-09 用新模型 0/2 + glm 127 回合 78 个 plan 被剥的实测得出同一结论；本次我从代码侧亲验。）
2. **强度天花板**：输入恒 0.5 → 经 `PerformanceDirector.ts:374-375,428` 的 `[0.62, 0.92]` 钳制 → 实播仅校准峰值的 **31%~46%**。

**三条独立证据链指向同一件事：探针"好看"是因为它自带一根逼表演的鞭子（默认 prompt 强制"害羞打招呼/点头肯定/身体语言连贯"，`scripts/probe_live2d_llm_performance.py:28-34`）并且只做结构性断言（唯一身体断言是 raw span ≥ 0.08，`:308`）；真机里没有那根鞭子，也没有任何门禁能发现这件事。**

---

## 0.补 第二轮追加（2026-09-12 晚）：时间线证据 + 三处自纠

### A. 按日期切开账本，模式非常刺眼

| 日期 | 轮次 | plan 段占比 | 有具名行为的轮次 | energy 恰 0.5 | 主模型 | 主要情绪 |
|---|---|---|---|---|---|---|
| 08-27 ~ 09-05 | 219 | **50~100%** | 25~74% | 14~58% | glm-5.3-flash | playful/happy/neutral |
| 09-06 | 22 | **0.0%** | 36% | 73% | glm-5.3-flash | happy/playful/pout |
| 09-07 / 09-08 | 18 | **0.0%** | 75% / 40% | 50% / 56% | glm-5.3-flash | playful/pout |
| **09-10** | 31 | **0.0%** | **0.0%** | **83%** | **deepseek-flash** | pout:15, happy:13, neutral:10 |
| 09-11 | 13 | **0.0%** | 15% | 62% | deepseek-flash | pout:10, happy:5 |
| **09-12** | 18 | **0.0%** | **5.6%** | **12.9%** | deepseek-flash | **pout:17**, happy:5, calm:4 |

三条结论：
1. **`plan 段占比` 从 09-06 起恒为 0.0%** —— 这不是退化，是**09-05 的协议瘦身决定**（`app/runtime/character_intent.py:126-129` 明写 "motion_plan intentionally NOT parsed from LLM segments (2026-09-05 protocol slimming)"）。所以"空演率"在当前时代**不是 73.7%，而是 100%**（我第一轮的 73.7% 是把两个时代混在一起算的，**自纠**）。
2. **`有具名行为的轮次` 在 09-10 掉到 0.0%**，正好与主聊模型换成 `deepseek-flash` 重合（`usage.model` 实测）→ 新模型几乎只吐 `behavior='speak'`。
3. **`energy 恰 0.5` 在 09-12 降到 12.9%** → `docs/performance-visual-review-queue.md:27` 那条"74%→15%"的修复**确实在 09-12 生效了**（09-10 时还是 83%）。
   另：最近 60 轮里有 **7 轮 `tts.failed: HTTPConnectionPool(...)`**（约 12%），TTS 挂掉会走 `scheduleFallback` 路径，值得单独看。

### B. 三处自纠（都是我自己先前说错的）

1. **"空演率 73.7%"是混时代平均值** → 当前时代（09-06 起）是 **100%**；且 26.3% 那部分来自 08-24~09-05 的旧数据。
2. **"空回复兜底导致恒定 0.5"——被证伪**。我怀疑 `app/runtime/steps/decision_step.py:344-357` 的 `empty_reply_fallback`（它硬写 `behavior:"speak", energy:0.5, intensity:0.5`）在真机上大量触发。实测：**所有日期的 `fallback 轮次占比 = 0.0%`、带 `empty_reply_fallback` 标签的段 = 0.0%**。假说作废，我不采信它。
3. **我用作 P0"基线"的那批录像（`accept_after*.mp4`）是 2026-09-02 录的，比 09-07/09-08 的通道重排更早** → 它们**不能代表当前代码**，只能代表"她当初觉得不好的那个时代"。当前代码的观感只能用**真机采屏**测（仍待她打开应用）。
   顺带：这批原语**已经**被重新指向活通道了——`MotionAction.ts:362-382` 的 `tilt_left/right` 用 `head.z ±13.5°` + 耳部重音，`:394-405` 的 `sway` 用 `head.z ±5.8°` + `eye.x`（`body.x` 只留 ±2.2 残量），`:383-391` 的 `lean_forward` 走 `head.y 4.5`。所以"原语踩死通道"这条**不成立**。

### C. 由此得到的当前时代真实诊断（一手数据）

真机不生动的链路是**上游规格被抽空 + 幅度二次衰减**，而不是"前端没动作可编"：
- 前端**不空**：`performance-recipes.ts:118-137` 的 `EMOTION_BEATS` 覆盖 17 个情绪（含 `neutral`/`pout` 各 5 个原语），`PerformanceDirector.ts:340` 在 behavior 不是具名族时回落 `emotionBeats(emotion)` —— 所以 `speak` 段**仍会编舞**。
- 真正缺的是**上游的多样性**：没有 plan（设计如此）、behavior 几乎恒为 `speak`、情绪 74% 压在 pout/happy、intensity 均值恒 ~0.5。
- 加上幅度二次衰减（R2）与"情绪只染色脸 + ≤3° 静态体态"的设计边界（前一位 agent 的审查结论），最终观感就是"慢速微漂"——正是她的描述。

### D. 运行中实例测量（第三轮，**当前构建** `frontend/dist` 2026-09-12 01:10）

方法（**不依赖用户的 Electron，也不需要她做任何操作**）：起独立 bridge 于 **19216**（不占她的 19206）→ Playwright 打开真实页面 → 60s 待机，两条独立口径：
- **参数级**：`python scripts/probe_live2d_continuity.py --url http://127.0.0.1:19216/ --duration 60`（20Hz，233 样本，全量存 `.tmp/metric/continuity_idle.json`）
- **像素级**：`.tmp/metric/record_idle.py`（录 60s 视频）→ `.tmp/metric/motion_metric.py`（裁剪后逐帧差分）

| 口径 | 结果 |
|---|---|
| 运行时自报 `activity` | **idle 115/115**（纯待机，无语音干扰） |
| 运行时自报 `expression` | **重置 111 / happy 4** |
| **`activeRequests > 0` 的采样数** | **3 / 115 = 2.6%（约 1.5 秒）** |
| 参数跳变（阈值 0.28） | **3 次，全部是 `ParamEyeBallX`**：dN = **0.474 / 0.379 / 0.285** → 视线是"弹"过去的，不是滑过去的 |
| 冲突帧 / 争用参数 | 0 / 无 |
| 像素（角色框 250–730 × 10–520） | mean **1.93**、median 1.39、p90 3.55、`>1.0` 占 **68.8%**、`≈0` 占 5.7% |
| 像素（脚本默认裁剪，**与参考同口径**） | mean **0.859** vs 参考 AVG 5–6 → **约 1/6** |

平均每样本位移（占各自量程，越大越"动"）：
```
ParamBreath      0.04444   ← FAINT（静态幅度不可见，只有节奏）
ParamEyeBallX    0.02238   ← ALIVE
ParamBodyAngleX  0.01975   ← DEAD
ParamBodyAngleZ  0.00931   ← DEAD
ParamAngleX      0.00795   ← ALIVE 强
ParamAngleZ      0.00653   ← ALIVE 强
ParamEyeBallY    0.00559
ParamBodyAngleY  0.00418   ← DEAD
ParamAngleY      0.00294   ← ALIVE 强（最小）
```
→ **三条 DEAD 轴合计 0.0333，三条 ALIVE 强头轴合计仅 0.0174**（不到"呼吸"一条 0.0444 的一半）。**待机态的运动预算确实主要压在看不见的通道上**——这条从"09-08 的人工判定"升级为"当前构建的机器实测"。

**口径警告（必须带着看）**：
1. Playwright 录像**首帧是白帧**（YAVG=235），把 `max` 抬到 192 —— 那是伪影，**不是动作幅度**，引用时不要用 max。
2. 本录像 26fps、验收录像 29fps，每帧差分受 dt 影响（≈13%），**跨录像只能比"脚本默认裁剪"这一个同口径数字**（0.859 vs 0.667~1.240，同一量级）。
3. 待机动作密度：运行时只报 2.6% 采样有活动编排，而标称节拍是 6.5–13s 一次（60s 应有 5–9 次）→ **实际密度约为标称的 1/3**，与 09-09 审查的 ⑤（自主环视掐断待机动作）方向一致。

**本轮新发现（新增待办）**：**待机视线跳变 3 次/分钟**，单次幅度达量程的 28–47%/50ms。这是"闪现"类缺陷——他 09-08 修过**头部**闪现，**视线这条一直没修**。

---

## 1. 本次测试的原始证据（可复核）

- 账本脚本：`.tmp/audit/turns_audit.py`（只读打开 `data/runtime/turns.db`，`mode=ro`）。命令：`& 'D:\conda\python.exe' .tmp\audit\turns_audit.py`
- 参数死路：`app/runtime/character_intent.py:126`、`app/transport/emitter.py:99,119-120`；旁证 `app/runtime/steps/live2d_step.py:25-39`（同样走 `from_llm_segment`，故同样拿不到 plan）
- 探针口径：`scripts/probe_live2d_llm_performance.py:21,89-95,308`（唯一身体断言 `>= 0.08`）
- **历史录像实测（本人 2026-09-12，工具 `.tmp/metric/motion_metric.py`，三种裁剪并排）**：

| 录像（60-65s，1050×999） | 裁剪 | mean | median | p90 | max | 最静 10s | >1.0 帧占比 |
|---|---|---|---|---|---|---|---|
| `accept_after.mp4` | 脚本默认 | 1.240 | 0.813 | 2.847 | 6.777 | 0.446 | 42.4% |
| | **角色区** | **1.648** | 1.065 | 3.799 | 9.126 | 0.597 | **52.9%** |
| `accept_after2.mp4` | 脚本默认 | 0.919 | 0.756 | 1.447 | 12.287 | 0.681 | 25.2% |
| | **角色区** | **1.217** | 0.998 | 1.924 | 16.619 | 0.914 | **49.7%** |
| `accept_after3.mp4` | 脚本默认 | 0.667 | 0.533 | 1.057 | 13.966 | 0.435 | 11.8% |
| | **角色区** | **0.881** | 0.692 | 1.397 | 18.709 | 0.587 | **23.6%** |

  参考基线（`docs/acceptance-motion-curve.ps1:3`）**AVG 5-6 / 峰值 15-20 / 永不归零**；Neuro 参照（`neuro-liveliness-benchmark.md:13-16`）**90% 的帧有可测运动、静止从不超 1s**。
  → 同口径（脚本默认）比参考低 **约 5-9 倍**；角色区口径下"可测运动帧占比"只有 **24%~53%**（参照 90%）。
- ⚠️ **自纠两处（都是我自己上一轮说错的）**：
  1. 我先前说"0.67 含 UI 文字污染、角色真实运动量更低"——**方向错了**。实测：裁到角色区后均值**升高**（0.667 → 0.881，另两条 1.24→1.65、0.92→1.22），因为裁剪去掉了静态的浏览器 chrome 与大片深色背景。所谓"文字污染"在**这批验收录像里并不成立**；它成立的是我在 1280×900 那批静帧上看到的现象（那里聊天面板从 x≈870 起，确实落进默认裁剪）。
  2. **这批"验收录像"根本不是桌面应用**：取一帧目视（`.tmp/metric/layout_probe.png`）可见它是**浏览器窗口里的 `localhost:5173`**（有标签栏与地址栏）。所以它连"真机"都不算——探针/验收与真机之间**还差一层**（Electron 窗口 / 窗口模式 / 宠物模式 / DPR 都不同）。
- 其他观察：最近 200 条里 `phase=failed` 23 条（全库 500 条中 failed 236 条 = 47%），reason 字段为空（`error` 对象没有 stage/name/type），值得单独查但不是本计划目标。

**判读纪律（沿用）**：LLM（我）的静帧视觉**不能**用于动作质量判断——2026-09-12 盲测实测 **排序 0/3 命中**，且把我的"高置信判断"证伪（详见交接文档 §7）。所有结论只采信机器数字 + 用户的一句话。

---

## 2. 根因排序（杠杆 × 证据强度）

| # | 根因 | 证据 | 杠杆 |
|---|---|---|---|
| **R1** | **上游表演规格被抽空**：当前时代（09-06 起）plan 占比 **0%**（09-05 协议瘦身的设计结果，非退化）；**09-10 起具名行为 0%**（换 `deepseek-flash` 后只吐 `speak`）；情绪 74% 压在 pout/happy；intensity 均值恒 ~0.5 | 本次账本按日期切片（§0.补 A） | **最高——前端再努力，接到的是空规格** |
| **R2** | **幅度天花板**：强度输入恒 0.5，再被钳到 0.62-0.92 → 实播 31-46% | 本次账本 + `PerformanceDirector.ts:374-375,428` | 高 |
| **R3** | **速度/动力学**：~~红线把快速 stroke 一起禁了~~ → **已亲验证伪**：审计器 v2（2026-09-05）已把"一刀切"换成预算制（`audit-motion-quality.mts:1-10`，预算 `nod 120 / react 130 / speak 100`，`:16-19`），快速有意 stroke 现已**被允许**。**残留的真问题**：(a) 预设峰值能否真正跑到（09-08 的每拍乘数压缩，见 R2）；(b) 该审计器的"全身协调"指标 `sync` 用的是 `head.z` × **`body.x`**（`:13,50-51`）——**正是被判视觉死亡的通道**，等于在优化一个眼睛看不见的指标 | `frontend/src/character/audit-motion-quality.mts:1-10,13,16-19,50-51`（本人亲验） | 中（原判"高"下调） |
| **R4** | **表情不可见**：`emotionHoldMs=900` 的 deferral 语义下**单段回复的短情绪永不显示** | `live2d-layer-review-2026-09-09.md:22`【待亲验】 | 中高（177 轮里大量单段/双段） |
| **R5** | **待机密度不足**：标称 6.5–13s 一次待机动作，实测 60s 内只有 **2.6% 采样**有活动编排（≈1/3 标称），与自主环视（5.5-11s）掐断待机动作的方向一致 | 本次实测（§0.补 D）+ `live2d-layer-review-2026-09-09.md:22` | 中（"静着像发呆"的来源） |
| **R8** | **待机视线闪现**（本轮新发现）：60s 内 **3 次 `ParamEyeBallX` 跳变**，单次幅度达自身量程的 **28–47%/50ms** → 视线是"弹"的不是"滑"的 | 本次实测（§0.补 D） | 中（廉价感；头部同类问题 09-08 已修，视线未修） |
| **R6** | **验收口径错**：探针唯一身体断言是 raw span ≥0.08（在死亡通道上），无任何视觉断言；验收脚本裁剪含 UI 文字 | 本次实测 | 中（不改它，R1-R5 改完也看不见效果） |
| **R7** | 死管道/死实体：后端 motionPlan 管道、`registerAll`、`channel` 字段空转、4 个游离测试 | `live2d-layer-review-2026-09-09.md:16,18` | 低（清理项，降复杂度不升观感） |

---

## 3. 分阶段计划

### P0 观测（前置，必须先做；风险 0）
把"生动"变成几个机器数字，否则后面每一步都无法验证。
- **工具已就绪**：`.tmp/metric/motion_metric.py`（本人 2026-09-12 写并跑通）。对任意录像/采屏，按三种裁剪（整幅 / 脚本默认 / 角色区）输出 `mean / median / p90 / max / 最静 10s / >1.0 帧占比 / ≈0 帧占比`。
- **基线已拿到**（历史录像，见 §1 表）：角色区 mean **0.88 / 1.22 / 1.65**，可测运动帧占比 **24% / 50% / 53%**（Neuro 参照 90%）。
- **还缺的一步（需要用户配合）**：真实应用（Electron）的采屏基线。命令：
  `ffmpeg -f gdigrab -framerate 30 -i title=Aurora -t 60 -c:v libx264 -pix_fmt yuv420p real.mp4`
  （窗口模式与宠物模式各录一次，对比 R2/`performance-visual-review-queue.md:33` 的 GPU 回退嫌疑）
- 裁剪框要**按帧自动定位角色包围盒**（面板开合会让模型整体漂移，固定坐标会跑偏）。
- 期望：真机基线大概率显示"可测运动帧占比"远低于 90%、"最静 10s"远高于参考 —— 把"不生动"钉成可回归的数字。

### P1 上游表演规格（最高杠杆；已按第二轮证据重写）
- **事实先摆正**：`speak` 段**已经**会编舞——`PerformanceDirector.ts:340` 在 behavior 不是具名族时回落到 `emotionBeats(emotion)`，而 `performance-recipes.ts:118-137` 的 `EMOTION_BEATS` 覆盖 17 个情绪（`neutral`/`pout` 各有 5 个原语）。所以增益**不在"让它有动作"，而在给出更丰富、更贴合的规格**。
- 目标（两条，按风险从低到高）：
  1. **本地派生 behavior**：当上游只给 `speak` 时，用 (emotion + 文本特征 + energy) 在**本地**选一个具名族（如 pout→`shrug`/`disagree` 语气、happy→`nod`/`sway`）。不扩大 LLM 契约、不碰后端——符合前一位 agent 的"奥卡姆 / 只做本地配方"裁决。
  2. **上游提示词示例**：把"尽量给出具名 behavior"作为 soft 约束写进 prompt 编译器示例（**不改协议字段，只改示例**），参照 `docs/performance-visual-review-queue.md:27` 那次成功的 energy 示例修法（09-12 实测生效：energy 恰 0.5 从 83%→12.9%）。
- 改动面（预计）：`frontend/src/character/performance/performance-recipes.ts`（新增派生选择器）、`PerformanceDirector.ts:332-346`（入口），必要时 prompt 示例文本。
- 验证：P0 运动量数字 + 前端 trace 的 behavior 分布（目标：具名行为轮次占比 **0~6% → ≥40%**）+ 用户一句话。
- 风险：低-中（本地派生不动裁决层；prompt 示例改动需重启并跑 Python 回归）。

### P2 幅度（让 0.5 不再等于半幅）
- 目标：幅度跟随能量/情绪（VAD arousal 通道已存在），并且**消除"恒定 0.5"这个天花板**
- 方向：在**能量分档**里放大（而不是全局乘常数，避免又回到"整体变夸张/变慢"）；核对 `energy` 上游为何恰 0.5 占一半（注意与 `performance-visual-review-queue.md:27` 声称的"74%→15%"口径差异：他记的是"每轮"，我测的是"每段"）
- 改动面（预计）：`PerformanceDirector.ts:358-375,424-428`、`AmbientPerformanceEngine` 的 energyGain 路径
- 验证：P0 的幅度分位（分档前后对照）+ 用户一句话
- 风险：中（幅度与"假"只有一线之隔 → 必须逐轴、逐档对照）

### P3 速度/动力学（原判"最高风险"已下调；真正的残留项见 R3）
- **前提更正**：审计红线的"一刀切"**已经不存在**——`frontend/src/character/audit-motion-quality.mts:1-10` 是 2026-09-05 的 v2，判据已改为**按预设的速度预算**（`:16-19`：`nod 120 / react 130 / wave 120 / speak 100 / tilt 90 ...`）+ **whip 硬判据**（0.18s 内反向且两侧 |v|>40°/s 才算硬快抖）。所以"快速有意的 stroke"在**审计口径上是被允许的**（100-130°/s），不需要再"解锁"。
- **真正残留的两件事**：
  1. **预设峰值能不能跑到**：09-08 的每拍乘数曾把 13.5° 压到 ~5°（已钳到 `[0.62,0.92]`，见 R2）。这一条应并入 P2 一起验证，而不是单独"解锁速度"。
  2. **审计器的 `sync` 指标用错通道**：`audit-motion-quality.mts:13,50-51` 用 `head.z` × `body.x` 判定"全身协调"，而 `body.x` 已被判定**视觉死亡**（`docs/live2d-axis-visibility-calibration-2026-09-08.md:32`）→ 该指标在优化一个眼睛看不见的东西，会**误导后续调参**。改法：把协调对象换成 ALIVE 通道（尾根 / 头 y-z 组合 / 耳）。
- 改动面：`frontend/src/character/audit-motion-quality.mts:13,16-19,47-52`（审计口径），必要时同步 `frontend/src/character/performance-scenarios.test.ts` 的预算锁定。
- 验证：P0 的幅度分位 + `scripts/probe_live2d_continuity.py` 跳变检测（阈值 0.28）+ 用户一句话。
- 风险：低-中（改的是审计工具与预算表，不动运行时裁决层）。

### P4 表情可见性
- 目标：单段回复的短情绪也要显示（修 `emotionHoldMs=900` 的单段盲区）
- 改动面（预计）：`PerformanceDirector` 的 deferral/hold 逻辑
- 验证：单段回复录屏 + 表情名序列（trace 的 `expression`）+ 用户一句话
- 风险：低-中（要避免表情"抢跑"盖住嘴型）

### P5 待机密度
- 目标：待机时"永不静止 > 1s"，且待机动作不被自主环视掐断
- 改动面（预计）：`IdleActionScheduler.ts` 与 `AutonomousAttentionController` 的互斥/重置
- 验证：P0 的最长静止时长（目标 ≤1s）+ 用户一句话
- 风险：中（"坐不住"是另一种失败）

### P6 验收门禁（把发现能力补上）
- 把 P0 的三个数字写进门禁（现在 `scripts/assert_quality_gate.py` 只卡延迟/重复率/人格分，`:29-32`）
- 把探针的 `bodyLanguageVisible` 从 raw span ≥0.08 换成**可见通道 + 像素口径**（`scripts/probe_live2d_llm_performance.py:308`）
- 风险：低

### P7 清理（低杠杆，但降低后续每次改动的成本）
- **删**（不复活）后端 motionPlan 死管道：按前一位 agent 的裁决——"跨模型契约越宽，换模型爆点越多，奥卡姆方向是删空转"
- `ParameterMixer.registerAll` / `ParameterContribution.channel` 空转 / `ParameterMixer.ts:304-337` 注释旧逻辑
- 收编 4 个游离测试（`frontend/package.json:13` 是手写清单；优先 `leak-arc`）
- 核实他留的 ①（`PerformanceDirector.staged` 播完不清除 → 可能 cue 一次性重放，置信 ~70%，**一个单元测试可裁决**）

---

## 4. 禁忌（来自前一位 agent 的实测教训 + 本次实测）

1. **不复活**后端 motionPlan 管道；要动就动"本地配方"这条活路。
2. 不给 `body.x/y/z` 排独立动作预算；标准眉 `ParamBrowLY/RY` 被刘海遮挡，眉表达只走 `Param211/212/217`。
3. 不走手臂通道（无骨骼，参数存在但弯不了）。
4. 不用静帧或 LLM 视觉给动作质量下结论（本次盲测 0/3，且有高置信假阳性）。
5. 不把"表演态"当日常常量（Neuro 歌回是**表演态**，日常/待机要按能量降档，但"永不静止 >1s"是全档底线）。
6. 判定"更好"前先有数字：**一次只动一样**，改完立刻用 P0 度量 + 用户一句话。
7. 改动前先跑相关测试；前端测试清单在 `frontend/package.json:13`，沙箱里 spawn 会 EPERM，用 `node --test --experimental-strip-types --test-isolation=none <files>`。

---

## 5. 需要用户拍板

1. **先做 P0 还是直接 P1？**（我建议 P0，因为改完没有度量就等于又一次"探针绿灯"）
2. **审计口径要不要修？**（P3 的残留项）`audit-motion-quality.mts` 的 `sync` 用死亡通道 `body.x` 作协调对象，会让后续调参对着看不见的指标优化——这条我建议做，风险低。
3. **P0 需要采你的真实屏幕**（60s）。当前服务全关（19201/19202/19203/19205/19206、5173 都未监听）、Aurora 窗口也不在 → **真机基线需要你先把应用打开**；打开后我立刻跑（窗口模式与宠物模式各一次）。
4. 我动手改代码前会**先列出精确改动面清单**（文件/行/连带测试）等你确认。
