# LLM 输出瘦身 · 交接文档

创建：2026-09-15 · 状态：**未动任何代码，仅完成证据收集与改动面勘察**

## 0. 一句话目标

模型的每一轮输出里，**约 85% 不是台词**；输入是输出的 7.2 倍。本任务的目标是
在**不损失任何现有表现力**的前提下，砍掉模型被迫产出却不产生效果的部分。

**边界（重要）**：这项工作与「穹妹声线包 / 逐情绪参考音频」是两条独立工作线，
**文件零重叠，不要混做**。混做会让回归定位变难。声线那条线的进度见
`.tmp/qiong-verify/`（未提交，仅本地验证产物）。

---

## 1. 结论先行

按「证据强度 × 收益 ÷ 风险」排序，建议分三批：

| 批次 | 项 | 收益 | 风险 |
|---|---|---|---|
| **第一批** | ① 删 `attention` | 每轮省 ~15–25 输出 token | **极低**：后端恒定默认值即可，前端契约不变 |
| | ⑤ 处理 `rules.max_segments_per_reply` 死配置 | 不省 token，消除误导 | 低（纯清理） |
| **第二批** | ② `final_reply` 降级为可选 | 省 ~13–17% 输出 token | **中**：修复路径依赖它，需单独设计 |
| | ④ 清 `motionPlan` / `naturalVAD` 死链路 | 不省 token，消除历史分析陷阱 | 中：要先将 trace 消费者扫清 |
| **第三批** | ③ 收紧 `contextTags` | 待测 | **高**：需要真实轮次验证模型是否遵守 |
| | ⑥ 输入侧（协议块本身） | 协议块占输入约 15%（**估算**） | 依附于 ①②③ 的落地 |

---

## 2. 实测基线（可直接复用的真值）

来源：`data/runtime/turns.db` 表 `turn_traces`，`phase='completed'`，最近 500 行。
查询方式：`sqlite3` 只读打开 `file:data/runtime/turns.db?mode=ro`，解析 `detail_json`。

**token 用量**（280 轮带 `usage`）：

| 项 | 中位 | p90 | 最大 |
|---|---|---|---|
| `prompt_tokens` | 4025 | 6515 | 16015 |
| `completion_tokens` | 458 | 997 | 6604 |
| `cached_tokens` | 2048（占输入 **43%**）| 3712 | 13312 |

**输出内容**（466 个分句样本）：

| 项 | 中位 | p90 | 最大 |
|---|---|---|---|
| 每轮分句数 | 2 | 2 | 4 |
| 每轮台词字数 | **55** | 90 | 338 |

**核心比率：每输出 1 个字台词 = 8.54 个输出 token。**
中位一轮台词约 55 字（≈60–80 token），总输出 458 token ⇒ **约 85% 的输出不是台词**。
输入/输出比 **7.2×**。

**字段实测分布**（466 个分句）：

| 字段 | 实测 | 判定 |
|---|---|---|
| `attention` | **466/466 = `user`，仅 1 个取值** | **退化，死** |
| `behavior` | 11 种：speak 71.0%、disagree 9.4%、greet 5.4%、comfort 3.9%、agree 2.4%、tilt/laugh 1.9%、nod 1.7% | 有信号，**保留** |
| `contextTags` | 201 个实例 / **90 种不同取值**，白名单只有 7 个直接生效 | 大部分无效，**收紧** |
| `energy` | 14 种取值，0.5 占 38% | 有分布，**保留** |
| `intensity` | 13 种取值，0.5 占 41% | 有分布，**保留** |
| `leak` | 66/466（14%） | 功能性，保留 |

---

## 3. 逐项改动面

> 下面每条都给出「证据 / 改什么 / 连带谁 / 风险 / 验收」。行号基于 2026-09-15 的
> 工作区状态（分支 `feature/expression-director`，工作区有未提交的流式投递改动，
> 与本任务无关，**不要动**）。

### ① 删除 `attention`（第一批，强烈建议先做）

**证据**
- 实测 466/466 全为 `user`，只有 1 个取值。
- 协议里**没有一条关于它的规则句**，它只出现在示例字面量中
  （`app/runtime/prompt_compiler.py:275` 的 shape、`:303-306` 的示例）。
- 词表在 `app/runtime/character_intent.py:15`：`ATTENTIONS = {"user","screen","away","neutral"}`，
  解析与回落见 `:131`（默认 `"user"`）与 `:155`（未知 → `"user"`）。

**改什么（保守做法，推荐）**
1. `app/runtime/prompt_compiler.py` — 从 shape 字面量（`:275`）和四个示例
   （`:303-306`）中删掉 `"attention":"..."`。
2. `app/runtime/character_intent.py:131,155` — 不再从 LLM 段解析；保持字段存在并恒定回落
   `"user"`。**不要删 dataclass 字段**，否则前端契约会破。

**为什么这样改**：前端仍在消费它（`frontend/src/character/performance/CharacterPerformancePolicy.ts:120-124`、
`controllers.ts:610-614` 用它做视线目标）。让后端恒定给默认值，前端零改动、功能零损失
——因为本来 100% 都是这个值。

**验收**
- `attention` 仍是 `"user"` 且前端照常工作（跑前端测试 + 手动起一次会话看视线）。
- 观察若干轮真实 `turn_traces`，确认 `performance.attention` 恒为 `"user"`（与改前一致）。

---

### ② `final_reply` 降级为「仅在产不出分句时才要」（第二批）

**证据**
- `app/runtime/response_validator.py:110-111`：只要有任何分句存活，`reply` 就被
  **分句文本拼接覆盖**。模型写的 `final_reply` 被丢弃。
- 唯一真实用途是修复路径：`app/runtime/steps/decision_step.py:252`、`:320-327`。
- 协议第 9 条（`app/runtime/prompt_compiler.py:288`）却要求**每轮都必须输出**它。
  ⇒ 每一轮都把台词**写了两遍**。

**改什么**
把协议规则 9 从「必须输出 `final_reply`」改成
「**当且仅当你无法按格式产出 `segments` 时**，用 `final_reply` 承载完整回复」。
保留字段与解析路径不变。

**风险（必须专门设计）**
- 修复路径依赖 `final_reply` 作为兜底文本。若 JSON 解析失败，模型可能两样都没给。
- 需要先确认 `response_validator.py` 的 prose 恢复路径（`_recover_sentence`，
  约 `:175-181`、`:333-341`）与 `decision_step.py` 的 fallback 分支在
  「无 segments 且无 final_reply」时会发生什么。**这一步必须在改之前读完并写测试覆盖。**

**收益**：省去每轮重复的台词，约 60–80 token / 458 ⇒ **13–17% 输出**。
（**这个拆分是推算不是实测** —— 见 §7。）

**验收**
- 构造一次「模型只回 prose 不回 JSON」的用例，确认字幕与语音仍然出现。
- 统计改动前后 `completion_tokens` 的中位数变化。

---

### ③ 收紧 `contextTags`（第三批，风险最高）

**证据**
- `app/runtime/character_intent.py:25-27` 白名单只有 7 个：
  `whisper, excited, reassuring, close-up, interaction, formal, somber`。
- 该处代码注释自带实测记录：**「500 轮里到达 97 种标签，只有这 7 个可用，89 个是惰性的」**
  （2026-09-11 测量），并写明**「模型无视『没有匹配就省略这个字段』的指示，除非提示词从这个列表重新生成」**。
- 本次复测：201 个标签实例里 **90 种**取值，含 `深夜`（中文）、`praise`、`greeting`、
  `screenshot`、`teasing`、`late_night` 等。
- 别名表 `_TAG_ALIASES`（`:44`）只覆盖少量中文/英文近义词。
- 前端的确在用它：`CharacterPerformancePolicy.ts` 用
  whisper(能量 ×0.58 / 过渡 520ms)、somber(×0.5)、formal(×0.62)、
  excited(×1.18 / 140ms / 动作 ×1.2)、reassuring(×0.78)、close-up、interaction。

**两个选项**
- **(a) 收紧提示词**：把词表收窄到 7 个 + 强化「无匹配则省略」，并给正反例。
  优点：保留全部现有表现力调节。缺点：代码注释已记录上次失败，**必须实测才知是否有效**。
- **(b) 删除字段**，改由 emotion 本地推导这些标签。
  优点：彻底省掉。缺点：会丢一批调节维度（formal/somber 还承担 energy 区间约束，
  见 `prompt_compiler.py:281`），属于表现力回退，需产品裁决。

**建议选 (a)**，并且**改动必须用真实轮次验证**：改完后连续跑 N 轮会话，
统计「能生效的标签」占比是否从 12% 上升。**只看代码不算验收。**

---

### ④ 清理 `motionPlan` / `naturalVAD` 死链路（第二批）

**证据（整条链路都是死的）**
- 协议明文禁止模型输出二者：`app/runtime/prompt_compiler.py:277`
  （禁止清单含 `motion plans`、`naturalVAD`）。
- `motionPlan`：`response_validator.py:101-108` 归一化 → `response_interpreter.py:155-163`
  再归一化 → `character_intent.py:161-165` **故意不解析进 intent** →
  `emitter.py:99` 明确从上报前端的键里排除 → **唯一存活处是 trace**
  （`app/runtime/turn_recorder.py:330-331`）。
- `naturalVAD`：只在 `response_interpreter.py:112-115` 被读一次（判断 `shy` 有无证据），
  随后由 `character_intent.py:148` 的本地 `EMOTION_VAD` 表覆盖；
  `emitter.py:115-118` 再覆盖/剔除。
  `character_intent.py:20-24` 的注释记录这是 2026-09-05 的协议瘦身遗留。

**为什么值得做**：`motionPlan` 在 trace 里存在这件事**已经误导过历史分析**
（详见项目记忆里的「`response.segments` 的 motionPlan 陷阱」）。清理它是在
消除一个已知会骗人的证据源。

**风险 / 前置**
- trace 中 `motionPlan` / `naturalVAD` **实测 466/466 分句都有**——但那是**后端写入**的，
  不代表模型输出。清理前必须先 grep 全仓库确认没有其他消费者
  （含 `scripts/`、`tools/`、前端、以及离线分析脚本）。
- 若决定保留 trace 字段以便对比历史，则在文档里标注「此为本地推导值，非模型输出」。

**收益**：不省 token（除非模型违反协议输出）。省认知负担 + 消除误导。

---

### ⑤ `rules.max_segments_per_reply` 死配置（第一批）

**证据**
- 定义处：`config/characters/jingyu/character.json:23`、`monika/character.json:24`、
  `alice/character.json:23`，以及 `app/character/catalog.py:573`、`:904`（值为 `5`）。
- **全仓库零读取**。`rules` 的唯一消费者是 `app/character/registry.py:74`，
  只读 `rules.emotion_words`。
- 实测每轮分句数中位 2、最大 **4** —— 说明当前**没有任何硬上限**在起作用，
  分句数只受提示词那句「1-2 句，仅当真转折时 2-3 个」约束
  （`prompt_compiler.py:273`、`:276`）。

**两个选项（需裁决，别默默选）**
- **(a) 删掉**：承认它从未生效，清理配置噪音。
- **(b) 接上**：让它真的生效。**注意这是行为变更**——当前模型可以输出 4 个分句，
  接上 `5` 的语义或改小数值都会改变真实分句行为，会影响 TTS 分段合成与前端节奏。
  需要单独评审 + 真机验证。

---

### ⑥ 输入侧：协议块本身

- 协议块在 `app/runtime/prompt_compiler.py:270-307`，约 **2600 字符**。
- 它在**每一轮的输入**里。粗估 **600–700 token**（**估算，未用 tokenizer 验证**），
  占中位输入 4025 的约 **15%**。
- 因此 ①②③ 每删一个字段，省的是**双向**的（输出 + 每轮输入）。
- **真正的输入大头不在这里**：输入中位 4025，协议块只是其中一块。
  要系统性瘦身输入，需要先弄清输入构成（系统提示 / 人格 / 记忆检索 / 历史 / 工具）。
  `turn_traces.prompt` 里存了 `view` 与 `contextBudget`，是现成的入手点
  （本次未展开，**留给下一个接手的人**）。

---

### 附：小项

- **`durationMs`**：`character_intent.py:134,157` 接受 `0 < x <= 10000` 的模型值，
  但 `tts_step.py:415-418` 会用**实测音频时长**覆盖它
  （`emitter.py:107-114` 优先取实测值）。协议里**从未提到**这个字段（不在
  `prompt_compiler.py:277` 的禁止清单里）。⇒ 建议在禁止清单里补上 `durationMs`，
  或什么都不做（模型本来也不该输出）。

---

## 4. 明确不做

- 不动 `emotion` / `behavior` / `energy` / `intensity` / `leak` / `text` —— 都有实测分布，是活字段。
- 不动 `tool_calls` —— 功能性字段，虽然在多数轮次为空。
- 不动 `config/emotion_vocabulary.json` 与 `EMOTIONS`
  （`app/runtime/character_intent.py:8-13`）。它由后端生成，且有后端测试断言一致 +
  前端同步测试 `frontend/src/character/emotion-vocabulary-sync.test.ts`。改它会同时破坏两侧。
- 不动工作区里已存在的未提交改动（流式文本投递相关：`tts_step.py`、`stream_reply.py`、
  `turn_stream.py`、`bridge/server.py`、前端 `PerformanceDirector.ts` 等）。
- **不与穹妹声线包的工作混做。**

---

## 5. 执行顺序建议

1. **先做 ① + ⑤**（低风险、高确定性），单独提交。
2. **再做 ④**（死链路清理），单独提交；前置是先 grep 清消费者。
3. **② 需要先设计**（修复路径），设计完再动手，单独提交。
4. **③ 最后做**，且必须带真实轮次验证，单独提交。
5. **⑥** 依附于上面落地后重新测量，不要提前估算。

每一步：**改前跑一次全量测试 → 改 → 再跑一次 → 对比 `completion_tokens` 中位数变化。**

---

## 6. 测试与验收

**后端**
```bash
D:/conda/python.exe -m pytest tests/ -q -p no:cacheprovider --basetemp=.tmp/bt-slim
```
- 基线（2026-09-15 实测）：**1195 passed, 30 skipped, 77 subtests passed**（132 秒）。
  文档旧记录的 993 已过期。
- `--basetemp` **必须显式传且用固定名**（AGENTS.md 根目录纪律：曾经手敲递增命名造出
  142 个目录 / 1.6 GB）。名字被 pytest 每次清空 ⇒ 稳态一份。
- 相关测试：`tests/test_decision_streaming.py`、`tests/test_turn_stream_delivery.py`、
  `tests/test_v3_event_registry.py`、`tests/test_character_catalog.py`。
  **注意：`tests/conftest.py` 里没有任何 fixture**，声线/角色测试的 helper 都是文件内局部函数。

**前端**
```bash
cd frontend && npm run typecheck && npm test
```
- **坑**：`frontend/package.json` 的 `test` 脚本用的是**显式文件列表**（不是 glob），
  新增测试文件必须手动加进那个列表，否则静默不跑。

**契约同步（若碰 `emotion` 词表才需要，本任务不需要）**
- 后端测试断言 `config/emotion_vocabulary.json` 与 `EMOTIONS` 一致；
- 前端 `emotion-vocabulary-sync.test.ts` 断言前端表与 JSON 一致。

**真机验收（③ 必须）**
- 起应用跑 N 轮真实会话，从 `data/runtime/turns.db` 统计：
  - `completion_tokens` 中位变化
  - 能生效的 `contextTags` 占比（当前 12%）
  - `warnings` 里的 `context_tags_unrecognized` 计数
  - 主观：表现力有没有下降（**需要用户听/看，不能只看指标**）

---

## 7. 证据强度声明（哪些是实测、哪些是估算）

**直接实测（可信）**
- §2 全部 token 与字段分布：本会话用只读 SQL 从 `turns.db` 当场算出。
- 协议块之外的字段去向：部分由我自己读代码确认
  （`character_intent.py` 的 `BEHAVIORS`/`ATTENTIONS`/`CONTEXT_TAGS`/`_TAG_ALIASES`/`EMOTION_VAD`）。

**来自子代理代码勘察、我未逐行复核（接手者应自行验证）**
- `prompt_compiler.py:270-307` 协议原文（子代理逐字引用，我只核了结构与关键规则）。
- `response_validator.py:110-111` 的 `final_reply` 覆盖行为。
- `emitter.py` 的键白名单（`:85-88`、`:99`、`:115-118`）。
- `turn_recorder.py:303-335` 的 trace 白名单。
- 「`rules.max_segments_per_reply` 全仓库零读取」这一 grep 结论。

**估算（不可当结论用）**
- `final_reply` 占输出 13–17%：由「总输出 458 − 估算台词 token」倒推，**非直接测量**。
  要精确需改代码打点或从原始响应量。
- 协议块 600–700 token：按字符数估的，**未过 tokenizer**。
- 「输入 7.2 倍」含 43% 缓存命中，**未按计费口径重算**。

**已知的测量陷阱（本会话踩过，交接者要避开）**
- 项目里存在**两套互不兼容的「频谱质心」定义**：一套取前 32768 采样做单次全局 FFT
  （`.tmp/tts-mechanism-probe.py:39-42`），一套用 librosa 逐帧
  （`.tmp/tts_live_matrix.py:115`）。**在完全相同的音频上，前者比后者噪 22.6 倍**
  （535.2 Hz vs 23.7 Hz 标准差）。两套数字**不可比**。
  `docs/tts-emotion-findings.md` §6 的「±1500 Hz 波动」来自前者。
- **没有对照的音频指标不能下结论。** 任何音频实验都必须自带「相同请求重复 N 次」
  的噪声底格。

---

## 8. 接手者复核记录（2026-09-15，主 Agent 独立复核）

对 §7「来自子代理、未逐行复核」的条目做了独立复核，并有**两处对 §3 的修正**。

### 8.1 基线复现：§6 的 1195 对当前树有效

| 项 | 结果 |
|---|---|
| 后端 `D:/conda/python.exe -m pytest tests/ -q -p no:cacheprovider --basetemp=.tmp/bt-slim` | **1195 passed, 30 skipped, 77 subtests passed**（91.11s）|
| 前端 `npm run typecheck` | 干净 |
| 前端 `npm test` | **326 passed / 0 fail** |
| 前端 `npm run pretest` | **11 passed / 0 fail**（`npm test` 会自动带跑 ⇒ 合计 337）|

**这次运行是在工作区已含并行工作线改动的状态下取的**——`config/avatar_profiles/shirone.json`、
`frontend/src/character/MotionAction.ts`、`motion-action.test.ts`、`ui/SettingsPanel.tsx`
（Live2D 尾/耳幅度重排，改动注释日期 2026-09-15）。所以 §6 的 1195 **不是过期值，
可以直接当契约用**。§6 原先只给了后端基线，前端基线在此补齐。

### 8.2 ① 证据复核通过，但**漏了一条会变红的测试**

正面结论全部成立：
- `attention` 在协议里确实只在示例区出现、无规则句（协议块共 **7** 处，与
  `prompt_compiler.py:298` 注释自述一致）。
- 前端「零损失」成立，且原因可点名：`CharacterPerformancePolicy.ts:120-124` 在
  `intent.attention` 非 screen/away/neutral 时走**本地兜底分支**
  （`behavior==='think'` 或 shy/embarrassed/confused 且非 close-up ⇒ `away`，否则 `user`）。
  删字段后走的正是这条分支，与今天 100% 为 `user` 的现状**完全同路**。
  `frontend/src/character/attention-semantics.test.ts:1-14` 独立记录了同一结论。

**但按 §3① 的字面做法动手，会让一个后端测试直接变红**：

- `tests/test_personality_vocabulary.py:391-401` `test_examples_still_pin_attention`
  断言示例里**必须存在** `"attention"`：`attentions = re.findall(...)` 后
  `self.assertTrue(attentions)`。删掉示例里的字段 ⇒ `attentions == []` ⇒ 断言失败。
- 该测试**不是顺带的**：docstring 自称「CHARACTERIZATION of an unaddressed pin,
  **not an endorsement**」，并写明 loosening 需要「its own single-variable A/B plus a
  decision about what attention should mean」。它就是为拦住这类改动而写的绊线。

⇒ **① 的工作清单必须补一项**：把该测试**反转**为「示例里不含 `attention`」+「后端恒定
产出 `"user"`」，并在 docstring 里记录本次裁决（gaze 归属由本地策略决定、LLM 不参与——
`attention-semantics.test.ts` 已证实 away/neutral 均为本地合成）。**不要只把断言删掉。**

### 8.3 ⑤ 的范围被低估：死键是 **2** 个不是 1 个

全仓库 `rules` 只有**一个**消费者：`app/character/registry.py:74-75`，且只读
`rules.get("emotion_words", [])`。同一 dict 里的 `"avoid": ["Markdown"]`（与
`max_segments_per_reply` 同处 `catalog.py:573`、`:904` 和三个 `character.json`）
**同样零读取**：前端命中的 `avoid` 全是另一个字段
（`personality_profile.speech_style.avoid`，见 `personality_profile.py:59`）；
`catalog.py:50-53` 的 `_UPDATE_FIELDS` 白名单不含 `rules`，UI 也改不到它。

⇒ ⑤ 的清理面是 **2 键 × 5 处**。另注意 `tests/test_character_catalog.py:762` 有
`assert after["rules"] == before["rules"]`（tmp fixture 卡片），动手前先确认 fixture
自带的 `rules` 结构，再决定是「删这两个键」还是「删整个 `rules`」。

---

## 9. ① 已落地（2026-09-16）与其测量教训

§8.2 预判准确。以下是实施后的实测结果，以及一条**推翻我原估算**的测量结论。

### 9.1 实施结果

| 项 | 值 |
|---|---|
| 协议长度 | 5957 → **5824 字节**（−133，正好 7 × 19）|
| 协议里 `attention` 出现次数 | 7 → **0** |
| 后端 `character_intent.ATTENTIONS` | **保留**，恒定回落 `"user"`（前端视线目标所依赖）|
| 测试 | 按 §8.2 建议**反转**为 `test_attention_is_no_longer_asked_for`：断言协议里不再出现该字段 + 后端词表仍含 `user`。**断言未删除，是替换成更强的一条。** |
| 全量 pytest | **1215 passed, 30 skipped, 77 subtests passed** |

### 9.2 实测：**输出 token 的变化测不出来**

8 轮 A/B（HEAD 协议 vs 当前协议，同一提示词、同 8 条台词、同一 provider）：

| 轮次 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 均值 |
|---|---|---|---|---|---|---|---|---|---|
| 带 attention | 167 | 193 | 329 | 305 | 210 | 184 | 212 | 269 | **233.6** |
| 无 attention | 297 | 160 | 493 | 303 | 334 | 172 | 270 | 398 | **303.4** |

- **字段遵守确实生效**：对照组 16/16 个分句返回 `attention:"user"`，实验组 **0/16**
- **但输出 token 反而 +29.9%**——方向与预期相反

**这个数字不能当结论**，该实验有两个缺陷：

1. **未交替**：对照组 8 次跑完才跑实验组，任何时间漂移（provider 负载、模型自身波动）
   都会被误读成协议效果。TTS 侧的实验早已在脚本里写了 round-robin 交替
   （`.tmp/qiong-verify/verify_qiong.py` 的注解），LLM 侧两次 A/B **都漏了这一步**。
2. **噪声远大于效应**：增量 −33…+164，标准差约 75。要检测"少写一个字段"这种量级
   （约 20 token）的差异，**每组需要约 220 次**，现实中做不到。

### 9.3 由此确定的口径（后续所有瘦身项都按这个来）

- **字段级瘦身的收益只算在输入侧**：删掉多少字节 = 每轮省多少，确定性可算。
  ① 的输入收益 = **−133 字节/轮**（不分路角色与分路角色同样受益）。
- **不要声称输出侧省了多少 token。** 这个量级低于噪声底，任何"省了 N%"的说法都是噪声。
  同理，§2 里"约 85% 的输出不是台词"是**结构占比**（可算），不是"能省 85%"。
- **验证一次瘦身是否改变了行为，看比例指标**——字段遵守率、取值分布、警告计数——
  **不看 token 均值**。① 的验收证据就是"16/16 → 0/16"这个比例。
- **LLM 的 A/B 必须交替跑**，并把噪声底（同一条件重复 N 次）算出来再谈差异。

### 9.4 另需注意：本目录正被并行工作线使用

§8 是另一条工作线写的。若继续按本文件动手，**动手前先重读一遍全文**，
避免和并行改动撞车（2026-09-16 期间 `config/characters/jingyu/character.json`
就被另一条线改过：`reply_language` zh→en、`voice_id` alims→monika，均未提交）。

---

## 10. 输入侧的重量与落点（2026-09-16）

用户给出了本任务的判据，**不是省 token，而是**：「主要看有没有用、有没有被消费，
**重点这消费有没有落地**；输入也是——没用的提示词白白挤占 llm 注意力」。
所以下面按「**谁消费它 · 消费有没有落地**」列，不按体积排名。

### 10.1 静态块占了一次输入的大约 88%

`prompt.view` 在 trace 里是字面量 `"redacted"`（隐私设计），**分区体积无法从生产数据量**，
只能从代码与角色卡确定性地拼出来。方法见 `.tmp/qiong-verify/audit_prompt_weight.py`。

| 区块 | 字节 | ≈token | 出现 |
|---|---|---|---|
| `output_protocol` | 5824 | **1804** | 每轮 |
| `persona`（alice 卡实测） | 1837 | **1605** | 每轮 |
| `language`（LANGUAGE LOCK） | 196 | 60 | 每轮 |
| └ 其中的规则 5（禁止清单） | 254 | 73 | 每轮 |
| `temporal`（同一锚点发两份） | 26 | 7 | 每轮 ×2 |
| **静态合计** | **8137** | **≈3549** | |

对照：一次真实回合的输入中位 **4025 token** ⇒ **静态块约占 88%**。
（token 数为估算：CJK ≈1 token/字，ASCII ≈3.5 字符/token。**是估算，不是实测。**）

分路角色（选了外文声线）再 +348 字节协议 / +164 字节语言锁例外 ≈ **+146 token**。

### 10.2 输入侧的落点表

| 区块 | 谁在消费 | 落地了吗 |
|---|---|---|
| `output_protocol` | 模型输出的结构契约本身 | **是**（字段遵守率可测，见 §9.2） |
| `persona` | `persona.prompt_context` → 身份与语气 | **是**，但 1837 字节里有多少在起作用**未逐句验证** |
| `language` | 输出语言锁 | **是** |
| `temporal` ×2 | 时间感知 | **待验**：**同一个字符串发两次**，`prompt_compiler.py:183-184` 的注释声称是刻意的显著性修复并附了缓存实测，但"第二份有没有落地"没有被单独验证过 |
| **规则 5（禁止清单）** | **没有任何东西消费它** | **否**。理由三条：(a) 它是纯否定约束，而本项目自己的硬规则就有「提示词不加否定约束」（见记忆 `motion-craft-hard-rules`）；(b) 它禁的字段（`motionPlan`/`naturalVAD`/Cubism ID…）**模型本来就不会自发输出**——`naturalVAD` 早在 2026-09-05 就已从 LLM 契约里移除；(c) 254 字节 × 每轮 |

### 10.3 输出侧的落点表（对照）

| 字段 | 谁消费 | 落地证据 |
|---|---|---|
| `text` | TTS / 字幕 / 记忆 / 历史 | **是** |
| `emotion` | TTS 参考选择 + Live2D + 角色状态 | **是**（但 168 轮里 pout 95、top4 占 92.9%——**分布集中**）|
| `behavior` | 前端编排 | **是**（11 种取值）|
| `energy` | 前端 | **是**（14 种取值）|
| `intensity` | 前端 + 主导分句选择 | **是**（13 种取值）|
| `leak` | 前端 LeakArc | **是**（66/466 段）|
| `contextTags` | 前端 `CharacterPerformancePolicy` | **基本否**：201 个实例里 90 种取值，白名单只 7 个直接生效（代码注释自记「270 轮里仅 12% 带得上能生效的标签」）|
| `attention` | 前端视线 | **否** → 已于 §9 删除 |
| `motionPlan` | 仅 trace | **否**（协议已禁；`emitter.py:99` 排除）|
| `naturalVAD` | `response_interpreter.py:112-115` 一处 | **近乎否**（随后被本地 `EMOTION_VAD` 覆盖）|
| `final_reply` | 仅修复路径 | **否**（`response_validator.py:110-111` 每轮用分句拼接覆盖）|

### 10.4 由此得到的下一步排序（按「落点」而非体积）

1. **规则 5**：254 字节 / 每轮，**没有任何消费者**，且与本项目"不加否定约束"的既有结论冲突。
   最小改法 = 从协议里删掉该行（模型的输出结构由规则 3 的 shape 定义，不靠否定清单约束）。
   ⚠️ 前置：先确认 `tests/` 里没有断言规则 5 存在的测试（`test_personality_vocabulary.py`
   的教训——那里就有一条断言 attention 必须存在）。
2. **`contextTags`**：唯一"有消费者但基本不落地"的字段。要么收紧到白名单，要么删。
   必须用真实轮次验证（代码注释记着上次改提示词失败）。
3. **`temporal` 双发**：体积小（7 token），但"发两份相同字符串"值得用 A/B 验证第二份是否落地；
   若不落地则删一份。
4. **`persona`**：占 1605 token，是**第二大静态块**。它的落点没有被逐句验证过——
   这次审计**没能回答**"这 1605 token 里有多少真的在起作用"，因为验证它需要
   逐条改写 persona 并做真机对比。**这是本审计最大的缺口。**

### 10.5 一条独立发现：provider 网关在间歇性报错

审计期间（2026-09-16）active provider `openai`/`deepseek-flash` 开始间歇性返回
`400 MODEL_NOT_AVAILABLE`——**同一请求连发 5 次，1 次失败 4 次成功**。
- 与参数无关：`temperature` / `reasoning_effort` / `response_format` 逐个试都复现不出稳定规律
- 与请求内容无关：提示词含不含 "json"、长或短都出现过失败
- 朴素请求（不经 app 适配器）也会失败
- **`HTTPTTSAdapter`/LLM 适配器对 400 没有重试**，所以按这个失败率，应用里约每 5 轮可能有 1 轮直接失败

⇒ 这不是本文档范围的瘦身问题，但**会掩盖一切 A/B 实验**（本次字段卫生 A/B 就是被它打断的）。
动手做任何 LLM 实验前，先跑 `.tmp/qiong-verify/probe_providers.py` 确认链路是通的。


