# LLM 输入提示词大修 + 审计遗留项（2026-09-16）

## 0. 背景：为什么要大修输入

审计判据（用户定义）：**每个输入区块、每个输出字段，问三件事——有没有用、有没有被消费、消费有没有落地。**

按这把尺子量下来，输入侧和输出侧各有一批"没有落点"的东西：

| 侧 | 发现 | 状态 |
|---|---|---|
| 输出 | `attention` 466/466 单一取值 | 已删（协议 −133 字节） |
| 输出 | 规则 5 是纯否定约束，且模型本来就不输出那些字段 | 已删（协议 −255 字节），依据消融实验 |
| 输出 | `motionPlan` 前端管线不可达 | 已停上报（trace / emitter / live2d_step） |
| **输入** | **语言锁用"ONLY / NON-NEGOTIABLE"说完，再附一句例外 → 例外输掉** | **已修，合规率 20%→66%** |
| **输入** | **协议广告了模型做不到的行为（`listen`）** | **已修，越界 4→0** |
| 输入 | 人设里的 `LANG_*` 令牌与语言锁对打 | 已修（分路时移除） |
| 工具 | 字段审计器自相矛盾，无法被满足 | 已修 |

---

## 1. 已完成的改动与实测效果

### 1.1 语言锁重写 —— `speech_text` 合规率 20% → 66%

**问题**：旧措辞先说「you MUST reply in Chinese **ONLY** … This rule is **NON-NEGOTIABLE**」，然后追加「**EXCEPTION**: speech_text …」。**规则本身用绝对语气说了两遍"只能中文"，例外天生弱于它所在的规则**——模型选最安全的做法就是干脆不写 `speech_text`（漏写不构成违反"只能中文"）。

**改法**：把它改成**两个平级的、都必需的**要求，并写明漏写的后果。

```
LANGUAGE — this reply is written in TWO languages and BOTH are required:
  • "text" is what the reader sees: {language}. Every field except "speech_text" is also {language}.
  • "speech_text" is what the voice says out loud: {spoken}. The voice cannot speak {language},
    so a segment whose "speech_text" is missing or empty is UNREADABLE — treat it as a missing
    required field, not as an optional extra.
Say the same thing in both, each written naturally rather than word-for-word.
Do not mirror the language the user writes in.
```

协议规则 1 同步对齐（不再是 "one exception"）。

**实测**（同一批 20 条输入、同一角色卡 jingyu、同一 provider）：

| 阶段 | `speech_text` 合规率 |
|---|---|
| 改前（旧语言锁：ONLY + 例外） | **8 / 40（20%）** |
| 语言锁重写为"两种语言都必需" | **27 / 41（66%）** |
| **再补上示例区的双语示例**（见 1.1b） | **40 / 40（100%）** |

**零回归**：不分路角色的协议**逐字节不变**（5569 字节）——现有三个角色中两个不分路（alice、monika），完全不受影响。

### 1.1b 示例区注入双语示例 —— 66% → 100%

**问题**：双语规则**只有散文、没有示例**。而示例区上方的证据注释写着「模型锚定示例字面量**远强于**散文规则」（`attention` 7 处全在示例里、生产 466/466 是同一个注脚）。

**改法**：分路激活时，给示例区每一句 `"text"` 注入对应的 `"speech_text"`（`_EXAMPLE_SPEECH`，6 组中英对照）。分路协议 6226 → 6709 字节（+483，约 +120 输入 token，**仅分路角色付**）。

**实测**：合规率 **27/41 → 40/40**，且**字段审计失败归零**。

### 1.2 新增 `allowed_behaviors` —— 越界行为 4 → 0

**问题**：协议广告的是全局 `BEHAVIORS`（13 个，含 `listen`），而 shirone 实际只提供 11 个（**没有 `listen`**）。模型照单全收并输出 `listen`，字段审计 4/40 报错。

**根因**：情绪早就走 `allowed_emotions`（从 `live2d_models.json` 的 `prompt_emotions` 取），**行为没有对应的能力表**。

**改法**（照情绪同样的模式）：

| 文件 | 改动 |
|---|---|
| `app/runtime/presentation_capabilities.py` | 新增 `allowed_behaviors` 字段；`_snapshot_locked` 从模型配置的 `behaviors` 取，与 `BEHAVIORS` 取交集并排除 `idle` |
| `app/runtime/prompt_compiler.py` | 协议的行为表改用 `presentation.allowed_behaviors`，为空时回落全局 |

**实测**：字段审计 `behavior:in_model_palette` 失败 **4 → 0**。

### 1.3 人设的语言令牌（分路时移除）

`jingyu` 的人设以 `LANG_ZH_CN_ONLY` 开头，**这是第二个语言权威**，且夹在"例外句"与它的权威声明之间。按用户定的「**人设与他们无关**」，分路激活时从人设文本里移除 `LANG_*` 令牌，语言只由语言锁决定。

源码位置：`app/runtime/prompt_compiler.py` 的 `_LANGUAGE_TOKEN` 与 persona 发射处。

### 1.4 语言权威落点（不得放在第一位）

语言块**必须在第一位**（`tests/test_prompt_cache_layout.py` 锁定 `sources[0] == "language"`，稳定首块是 provider 前缀缓存依赖的）。因此"语言权威"写在**协议规则 1**（协议在人设之后）。

> 尝试过把语言块挪到人设之后，**被那个测试立刻拦下**——它干得对，那会破坏缓存布局。

### 1.5 字段审计器自身的一个 bug（已修）

`scripts/personality_field_audit.py` 的两条检查**互相矛盾**：

```python
if compound and not leak:  → 报「应已拆开」
if leak and compound:      → 报「仍带 leak，应已拆开」
```

**复合情绪不论有没有 leak 都被判错 ⇒ 该审计器不可能被满足。** 在 40 个分句上报了 11 次，**全是误报**。

**实测确认设计意图**：解释器确实把 `pout>happy` 拆成 `emotion='pout'` + `leak='happy'`（`app/runtime/interpreter/../response_interpreter.py:179-180`；实测 turn 级 `performance.leak='happy'`）。

**改法**：删掉"复合但无 leak"这条（协议**要求**写复合形式），保留"复合又带 leak"（那才是双重编码的缺陷）；`tests/test_field_audit.py` 的锁定测试同步改为断言新行为，并加了一个"双重编码应被报"的正例。

---

## 2. 回归验证

| 项 | 结果 |
|---|---|
| 后端 `pytest tests/ -q -p no:cacheprovider --basetemp=.tmp/bt-*` | **1217 passed, 30 skipped, 77 subtests passed** |
| 前端 `npm run typecheck` | 干净 |
| 前端 `npm test` | **329 passed / 0 failed**（另有 pretest 12） |

改动语言锁措辞后有两个测试变红（断言旧文案）。**它们是改强不是改弱**：原来只断言"声线语言不出现在提示词里"，现在**同时断言字幕语言与发声语言各自出现**——只测一边的话，一个"措辞正确但语言错位"的提示词也能蒙过去。

---

## 3. 剩余工作（按优先级）

### 3.1 `speech_text` 合规率 —— **已完成（100%）**

20 条输入 × 40 分句，合规 **40/40**，字段审计失败 **0**。关键杠杆是示例区的双语示例（见 §1.1b），不是散文措辞。

**若要继续加固**：可加大样本复测（当前 40 个分句，模型有明显的时间锚偏好，说明采样集中在一个时段）；以及验证 `speech_text` 的**质量**（是否与中文同义、是否逐字直译）——本次只量了"有没有"，没量"对不对"。

### 3.2 `final_reply` 降级（需先设计）

规则 9 要求每轮都输出，而 `response_validator.py:110-111` 每轮都用分句拼接覆盖它 ⇒ **台词写了两遍**。
**不能直接删**：`decision_step.py:252`、`:320-327` 的修复路径依赖它。改法：先读那条修复路径、确认"既无 segments 又无 final_reply"时的行为，再改成条件式。

### 3.3 `contextTags` 收紧（必须真机轮次验证）

白名单 7 个。**但本次实测 40 个分句里白名单外标签为 0**——与历史记录（90 种取值、仅 12% 可用）严重不符。**先查清是不是别人的改动已经解决了**，再决定要不要动。

### 3.4 `temporal` 双发 / `persona` 落点

- ~~`temporal` 与 `temporal_focus` 发同一个字符串两份，第二份的落点从未单独验证~~
  → **已完成（2026-09-16 审计+消融后删除）**。两份 `temporal` / `temporal_focus` 是**逐字节相同且相邻**的（各 105 字符），所以 2026-09-07「把后一份放在更靠近生成点处」这个理由**没有可作用的位置差**；`temporal_focus` 也不在 `prompt_config.py` 的可编辑源列表里，**没有任何角色能单独调它**。消融（真实编译器 + jingyu 卡，8 条依赖时钟的输入 × 2 臂交替，同一 provider，`.tmp/temporal-focus-ablation/`）：**两臂把时/星期/日期/「今天还剩几小时」全部答对，没有可测差异**，而它每轮花约 55 input token。已删除 `append_system("temporal_focus", …)`，`tests/test_prompt_cache_layout.py` 的对应断言同步改为「只有一份时钟」。输入侧静态块实测 2619 → 2564 token（jingyu）。
- `persona` 占 **1605 token**（输入侧第二大块），**落点完全未验证**——这是最大的缺口
  → 审计实测按当前角色卡分别是 **294 / 411 / 1161 token**（jingyu / monika / alice，`ContextBudget.estimate_tokens`），与 1605 不符，疑为量了不同版本的卡；落点仍未验证，缺口保留。

### 3.5 `emotion` → 逐情绪参考（唯一实测有效的 TTS 杠杆）

审计结论：LLM 现在能控制 TTS 的旋钮**一个都没有**——`speed_factor` 0/9 指标有效、`temperature` 0/9、`top_k` 3/9（弱且不可靠），**只有参考音频 5/9 有效（质心 25.4× 噪声底）**，而它是静态配置，LLM 碰不到。

详见 `docs/llm-tts-control-audit.md`。方案与改动面已设计，未实施。

### 3.6 flaky 测试（已诊断，未修）

`tests/test_runtime_pipeline.py::TestCharacterRuntime::test_recording_defers_queued_initiative_until_user_input_releases`

- **独立运行**多次**全部通过**（本会话 3/3 + 8 次测量被中断未得结果）
- **全量运行**失败 3 次

⇒ **关键线索：它只在全量运行中失败，不在独立运行中失败。** 这指向**测试隔离问题**（某个测试留下的状态破坏了它），而不是它自身不稳定，也不是被测代码的 race。

**下一次的直接动作**：用 `pytest --lf` 或固定随机序跑全量，定位与它相邻/共享状态的测试，而不是继续重复跑单测。

> **2026-09-16 已修，根因就是这个方向**：`tests/test_runtime_pipeline.py` 里 **mock 注册在 `ProviderFactory.discover()` 之前**，而 discover 会 import 每个 provider 包、每个包在 import 时又注册自己的 default 实现——于是 discovery 把刚注册的 mock **覆盖掉了**。实测（记在该文件的注释里）：旧顺序下这个 runtime 解析出 `SQLiteMemory` + `OpenAILLMProvider`，于是整个测试类起了真的记忆 ticker、主动测试**发出真实 LLM 请求**，套件静默依赖网络，而这个测试就死在那次 provider 20s 超时上（只有在兄弟测试已经先烧掉那次等待时才会通过——这正好解释"只在全量跑失败"）。修法是把 `discover()` 提到 mock 注册**之前**（discover 每进程只跑一次，之后再注册就对整轮生效）。所以它不是待查的 flake，是真实的隔离缺陷，已消除。

---

## 4. 验收标准

1. 后端全量 `pytest` 通过（当前基线 **1217 passed / 30 skipped**）
2. 前端 `npm run typecheck` + `npm test` 通过（当前基线 **329 passed**）
3. 每个提示词改动**自带对照**并量化：看**比例指标**（字段遵守率、取值分布、审计失败数），**不看 token 均值**——字段级差异低于噪声底，实测过测不出来
4. 音频/行为类改动必须自带"相同请求重复 N 次"的噪声底；**跨会话比较效应量不成立**（实测噪声底跨会话差 7 倍）
5. 不分路角色的协议**逐字节不变**这一性质必须保持

## 5. 相关文档

- `docs/llm-tts-control-audit.md` — TTS 旋钮审计（哪些参数真的能改变声音）
- `docs/llm-payload-slimming-handoff.md` — 输出侧瘦身交接（§9 测量口径、§10 输入侧重量与落点）
- `docs/bilingual-delivery.md` — 显示语言/发声语言分路的字段语义与排查方法
- `config/voices/README.md` — 声线包格式（含参考音频 3–10 秒硬约束）
