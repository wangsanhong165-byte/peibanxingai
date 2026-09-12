# 人格层 ↔ 记忆层 边界审计（仅审计，无任何改动）

**日期**：2026-09-12　**性质**：**只读审计**。本文件不含任何代码/配置/prompt 改动，
也不替任何一条线做决定；它只回答一个问题——**两条并行工作线在哪里会互相踩到**。

**为什么现在做**：`app/` 的 import 图是干净的，但两条线仍会撞车，因为重叠不在 import 上，
在**共享存储 / 共享模块 / 共享嵌入器 / 共享配置 / 共享文档**上。
实测：另一条线（记忆层）在 12:02 / 12:03 / 12:10 三次提交，并正在改
`app/bridge/server.py`、`app/runtime/steps/tts_step.py`、`stream_reply.py`、`turn_stream.py`、
`tests/test_decision_streaming.py`、`tests/test_turn_stream_delivery.py`。

---

## 0. 一句话结论

**记忆包是严格叶子**：`app/memory/**` 对 `app.runtime|domain|character|avatar|transport|bridge|providers`
的引用数为 **0**（无锚定全量 grep，已验证）。所以"重叠"不表现为循环依赖，
而表现为**五处共享面**，其中 **1–3 有真实风险**，4–5 是归属/文档问题。

---

## 1. 边界图（谁经过谁）

```
前端 ──WS── bridge/server.py ── RuntimeManager ── CharacterRuntime.handle_turn
                                                        │
                    ┌───────────────────────────────────┼──────────────────────────┐
                    │                                   │                          │
        MemoryRetrieveStep (接口边界)          DecisionStep/EmotionStep      Live2DStep/Emitter
                    │  ctx.memories                     │                          │
                    ▼                                   ▼                          ▼
        MemoryInterface 提供者                PromptCompiler 渲染           前端表演层
                    │                          （memory_summary/
        app/providers/memory/sqlite_memory.py   relevant_memory/
                    │                            character_state）
                    ▼
              app/memory/**（叶子：不反向 import 任何上层）

越过接口的"直连"只有三处（都属于 runtime 侧主动去拿）：
  * `app/runtime/management.py`（管理面：编译记忆、原型、删角色数据）
  * `app/runtime/initiative_memory.py`（主动发起的记忆选择 → 用 embedder）
  * `app/runtime/steps/emotion_step.py:172`（情绪二次意见 → 用原型分类器）
```

**关键点**：人格层拿到记忆的**唯一规范通道**是 `ctx.memories`
（`memory_retrieve_step.py:18-24`）→ 由 `prompt_compiler` 渲染成 prompt 块。
下面五处重叠，都不在这条规范通道上。

---

## 2. 五处重叠（按风险排序）

### 重叠 1（风险高）：**同一个 SQLite 库装两种状态**

`data/memory/memory.db` 里既装记忆层的 `memories` / `facts`，也装**人格层的状态与转录**：

| 表 | 谁的 | 证据 |
|---|---|---|
| `character_states` | **人格**（emotion / mood / CharacterSelf 连续性） | 建表 `app/memory/store.py:471`；读写 `:1362 save_character_state` / `:1379 load_character_state`；调用方 `app/runtime/runtime.py:808-810`、`app/providers/memory/sqlite_memory.py:249,355` |
| `logs` | 人格（逐轮转录，`character_id` 维度） | 记忆库实测 3180 行 |

**风险**：`app/memory/store.py:1474-1483` 的**旧角色迁移**会 `INSERT/DELETE character_states` 行
——即**记忆层的一次 schema/迁移动作会搬动人格状态**。人格连续性（上一轮情绪、心情趋势）没有独立哨兵。
**另一条线正在大改 `store.py`**（12:02 快照 422 行改动）。

**建议归属**：schema 与迁移由记忆层拥有，但**凡是碰 `character_states` / `logs` 的迁移，
必须跑一次人格侧哨兵**（放一条哨兵 `character_states` 行，迁移后断言仍在——做法同
`docs/memory-personality-audit-2026-09-10.md` §8.3 的哨兵实验）。

### 重叠 2（风险高）：**一个模块、两个主人**——`PrototypeClassifier`

`app/memory/prototypes.py:2` 的 docstring 自己写着：*"prototype matches (**emotion second opinion**,
**conversation-residue idle hints**, …)"*。同一个类服务两边：

| 消费者 | 位置 | 现状 |
|---|---|---|
| 人格：情绪二次意见（档 3） | `emotion_step.py:172` ← `emotion_prototypes.py:16` | **实测走不到**（档 1/2 永远供得上，257 轮 0 次） |
| 表演：闲散残留提示（idle tint） | `runtime/management.py:774-788` → `classify_residue` → 前端 `ResidueIdleTint.ts` | **是活的**（`residue-idle-tint.test.ts` 在跑） |

**风险**：记忆线**已经删过同类死重**（12:02 快照删了 `app/memory/reranker.py` 336 行、
`scripts/calibrate_reranker_gates.py` 等）。若哪天判定 `prototypes.py` / `emotion_prototypes.py` 是死重，
**会连带打断表演侧的活通道**；而人格侧已经裁定"保留+补观测"（交接文档 §7.1），那个决定**不在记忆线的视野里**。
**建议归属**：模块留在 `app/memory/`（它依赖 embedder 与向量缓存），但**删除或改签名前必须两边确认**。

### 重叠 3（风险高）：**一个嵌入器、三个消费者，其中两个没人量**

`app/memory/embedder.py`（记忆线正在改）的产出同时决定：
① 记忆检索；② 人格的情绪原型闸门；③ **表演的残留匹配**（`prototypes.py:102/137` 用 `get_embedder()`）。

**风险**：换模型/改标定/改归一化 ⇒ 表演侧（待机残留染色）与人格局（1.0% 命中率的二次意见）
**静默改变**。记忆线有实测纪律（他们的提交都带实测数字），但**他们的实测不会覆盖表演侧**。
**建议**：记忆线动 `embedder.py` / `retrieval.py` 标定 / 闸门时，前后各跑一次
`python scripts/personality_report.py`（看 leak / emotion 分布与 tag 分层）+ 前端
`residue-idle-tint.test.ts`。这是**唯一一条能被机器验证的跨线回归检查**。

### 重叠 4（风险低）：**共享配置语料，归属不清**

| 文件 | 谁读 | 证据 |
|---|---|---|
| `config/emotion_prototypes.json` | 人格侧（记忆包里的模块读它） | `app/memory/emotion_prototypes.py:19` |
| `config/conversation_residue_prototypes.json` | 表演侧 | `app/runtime/management.py:777,785` |
| `config/motion_semantic_corpus.json` | **无人读**（自述"未接运行时"） | `tests/test_motion_semantic_corpus.py:16`；`docs/motion-semantic-corpus.md:7` |
| `config/emotion_vocabulary.json` | 人格侧（本会话新增，集合单一真值） | `tests/test_personality_vocabulary.py` + 前端 `emotion-vocabulary-sync.test.ts` |

已有部分记录：`docs/semantic_services.md:37-39` 列了前两项。
**风险低**（都是只读语料），但"情绪原型算人格还是算记忆"没有明文，容易在重构时被其中一方搬走。

### 重叠 5（风险中）：**共享文档，行号会漂**

`docs/memory-personality-audit-2026-09-10.md` **同时装着两层结论**：
§17.1 / §17.2 / §17.3 是**人格**结论，其余是记忆层结论。
**另一条线 12:10 的提交正在改这份文件**（`e453e88`：+7/−3，改的是第 16 章合并门槛那段）。

我的交接文档 §7 用行号引用它（`:1303` / `:1331` / `:1339`）。**本轮核对：尚未漂移**；
但我本会话已经实测过一次漂移（§17.2 从 `:1311` → `:1331`，因为另一轮在自己的文档里加了更正块）。
**建议**：跨文档引用**只写章节号，不写行号**；非写不可时，引用前 `rg` 一次。

---

## 3. 此刻的活碰撞面（未提交改动）

> ### ⚠️ 更正（2026-09-12 15:5x）：下面那张表的"归属"列**是推断，且已被证伪**
>
> 初版的归属是从 `git status` + 我自己的知识**推断**的，不是证据 —— 因为 `1cb19de` 那次快照
> 把两条线（其实三条）的改动一起提交了，**从 git 反推归属不可靠**。
> 记忆线随后公布了自己的确切文件清单（写在交接文档 §"记忆线改过的确切文件清单"里），据此：
>
> - `app/runtime/steps/tts_step.py`、`stream_reply.py`、`turn_stream.py`、`test_decision_streaming.py`、
>   `test_turn_stream_delivery.py` —— **既不是我改的，也不在记忆线的清单里**。
> - 用 **diff 内容**复核（这才是证据）：`server.py` 是 `_prewarm_first_turn`（启动预热），
>   `decision_step.py` 是 `eager_text` 提前送达策略，`tts_step.py` 是 `_stream_text` ——
>   它们是一整套**流式/提前送达**改动，属于**第三条工作线**。
>
> ⇒ **结论：这棵树至少有三个写手。** 任何"人格线 vs 记忆线"的二分归属都是不完整的；
> 尤其 `app/runtime/**` 名义上归人格线，而第三条线此刻正在其中写代码。
> **本文件其余结论（"`app/memory/**` 是严格叶子包""五处共享面"）不受影响**，
> 它们来自 import 图与代码结构，不依赖归属推断。

| 归属（**推断，动手前必须核**） | 文件 |
|---|---|
| 人格线 | `docs/personality-layer-handoff.md`、`docs/PERFORMANCE_AUDIT.md`、`frontend/package.json`、`frontend/src/main.tsx`、`tests/test_personality_vocabulary.py` + 新增：`config/emotion_vocabulary.json`、`docs/personality-rubric.md`、`frontend/src/ui/telemetry-sink{,.test}.ts`、`frontend/src/character/{attention-semantics,emotion-vocabulary-sync}.test.ts`、`scripts/{personality_blind,sandbox_pytest_plugin}.py`、`tests/test_personality_blind.py`（**已于 `769f7ec` 提交**） |
| **第三条线（流式/提前送达，未命名）** | `app/bridge/server.py`（`_prewarm_first_turn`）、`app/runtime/steps/decision_step.py`（`eager_text`）、`app/runtime/steps/tts_step.py`（`_stream_text`）、`app/runtime/stream_reply.py`、`app/runtime/turn_stream.py`、`tests/test_decision_streaming.py`、`tests/test_turn_stream_delivery.py`、`data/tool_settings.json` |
| 两边都碰 | `frontend/package.json`（我加测试清单，记忆线 12:03 把它快照提交）；`app/runtime/steps/decision_step.py`（我的一行已在 `1cb19de` 里提交，现在的脏 diff 是第三条线的） |

### 接口重叠：`ResponseValidator` 现在有两个主人

- **人格侧**：改它的 `_emotion_supported`（接受复合 `surface>truth`）+ `ValidatedResponse` 新增 `warnings` 字段。
- **流式侧**：`stream_reply.py:21` import 它，`:55` 调 `ResponseValidator.spoken_text`。

**本轮核实结论：当前无破坏**（`spoken_text` 未被改动；新增字段有默认值，向后兼容）。
但**所有权未定义**，且两者都在"回复归一化"这个语义上做假设。

---

## 4. 一条本轮被否掉的猜想（诚实记录）

我原本怀疑：**流式路径会在归一化之前把 segment 字段推给前端**，于是前端会收到原始的
`emotion: "pout>happy"`（而我的 validator 修复只在后处理路径生效），造成前后端两个视图不一致。

**读完 `app/runtime/stream_reply.py` 后否掉**：它**只推文本**
（`:79 provisional_text` → `:83 stream.push_text`），**不推 emotion/attention/leak 字段**；
docstring 也写明"only the provisional text"。表演意图仍走 validate → interpret 之后的那条路。
⇒ **不存在"归一化被绕过"的问题**。

---

## 5. 建议两边约定的三条规矩（只是建议，不是改动）

1. **记忆线改 `store.py` 的 schema/迁移、`embedder.py`/`retrieval.py` 的标定或闸门时**，
   前后各跑一次人格侧的两个检查：
   `python scripts/personality_report.py`（emotion/leak/tag 分层）+
   前端 `residue-idle-tint.test.ts` 与 `vocabulary-coverage.test.ts`。
2. **删除 `app/memory/` 下任何模块前**，先 `rg` 一次 `app/runtime` + `app/domain` + `frontend/src`；
   特别注意 `prototypes.py` / `emotion_prototypes.py` 被表演侧与人格局各用一处，
   人格侧的"保留+补观测"决定记在 `docs/personality-layer-handoff.md` §7.1。
3. **跨文档引用不写行号**（或引用前重新 `rg`）：`docs/memory-personality-audit-2026-09-10.md`
   是两份结论共用文件，双方都在编辑。

---

## 6. 本审计的边界

- **只读了这些**：`app/memory/**` 的 import 图（两个方向的全量 grep）、`store.py` 的
  `character_states` 段与迁移段、`prototypes.py` 的 docstring 与 embedder 调用点、
  `emotion_prototypes.py`、`management.py` 的 `classify_residue`、
  `memory_retrieve_step.py`（全文）、`decision_step.py:73-142`、`stream_reply.py`（全文）、
  `tests/test_classify_residue_fallback.py`、`docs/semantic_services.md` 的配置清单，
  以及 `git show --stat/log/status` 的三次并行提交与当前工作区。
- **没读**：记忆层的检索/合并/抽取实现细节（那是另一条线的领域），
  也没有跑任何测试或改动任何文件。
- **结论性质**：重叠清单是**结构事实 + 风险判断**；"建议归属"是我的判断，不是测量。
