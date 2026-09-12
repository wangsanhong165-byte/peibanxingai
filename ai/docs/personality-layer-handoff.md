# 人格层审计 · 交接文档

> ## ⚠️ 共享工作区约定（2026-09-12 加入 —— 两个对话在同时改这棵树）
>
> 事实：分支 `feature/expression-director`，**117 个未提交改动、0 暂存**，两个 Agent 共用一棵工作树。
> 后果：**改同一个文件＝静默覆盖**（git 不会报冲突，因为没有分支、没有 merge）；
> 任何 `git checkout / restore / stash / reset` 都会**静默抹掉另一方的工作**。
>
> **约定（双方遵守）**
> 1. **地盘划分（2026-09-12 15:55 修订）**：记忆层那条线负责 `app/memory/**` 与记忆相关
>    `scripts/`、`tests/`、`docs/memory-personality-audit-*.md`；
>    **人格层（本文件这条线，已由用户确认由它负责整层）**负责 `app/runtime/**`、
>    `app/domain/character/**`、`frontend/src/**`（**含表演侧 `character/performance/**`**）、
>    `docs/personality-*.md`、`config/{avatar_profiles,live2d_models,emotion_vocabulary.json}`。
>    ⚠️ **`scripts/`、`docs/` 不按目录整片归属，按文件名分**——此前写"记忆层负责 `scripts/**`"是错的：
>    那会吃掉人格线的 `scripts/personality_report.py`、`personality_blind.py`、
>    `sandbox_pytest_plugin.py`，以及 `docs/personality-rubric.md`、
>    `docs/personality-memory-boundary-audit.md`。
>    **实际重叠（2026-09-12 用 `git diff` 逐文件核实，不是推断）**：记忆层这条线在人格层地盘里**只动过 1 个文件**
>    —— `app/runtime/steps/emotion_step.py`（23:40，加情绪第三档兜底观测），之后不再碰 `app/runtime/**`。
>    （此前本节曾写"人格层改过 `app/memory/compiler.py`、`prompts.py`"——**那条是错的**，
>    经 `git diff` 核实那些改动属记忆层自己，已删除该误指。）
>    **真正的结构性风险不是谁越界，而是两个工作流在接缝文件上天然重合**：
>    `app/memory/prompts.py`（抽取/人设提示词文本）、`app/memory/compiler.py`（编译出的上下文最终注入人设提示）、
>    `app/runtime/prompt_compiler.py`（组装人设+记忆）、`app/runtime/steps/emotion_step.py`（情绪→表演桥）。
>    这些文件双方都可能出于正当理由改动 → **改前必须在下面记一行**。
> 2. **动手前先看 mtime**：要改的文件若最近几分钟被动过、且不在自己的清单里 → **停手并说明**，不要覆盖。
> 3. **禁止** `git checkout/restore/stash/reset`（会抹掉对方未提交改动里的对应部分）。
> 4. **跑测试的人对整棵树负责**：套件是全量的，"我这边绿了"≠对方的改动没问题；
>    报告测试结果必须写明"跑的是哪个时刻的树"。
> 5. **尽快提交一个回滚点**（任一方或用户决定）：117 个未提交改动目前**没有任何恢复点**。
>    **2026-09-12 已执行**：记忆线提交了快照 `1cb19de`（+ `d28bd44` 补 `frontend/package.json`，
>    + `e453e88` 合并门槛）。回滚：`git reset --hard 229e8fa` 或 `git revert 1cb19de`。
>    **人格线基线 `769f7ec`**（2026-09-12 15:55，14 文件 +1076 行）：只提交人格线自有文件，
>    未触碰他人未提交改动；回滚 `git revert 769f7ec`。
> 6. ⚠️ **这棵树至少有三个写手，不是两个（2026-09-12 15:5x 用 `git diff` 内容核实）**：
>    当前未提交的 `app/bridge/server.py`（`_prewarm_first_turn`）、
>    `app/runtime/steps/decision_step.py`（`eager_text` 提前送达策略）、
>    `app/runtime/steps/tts_step.py`（`_stream_text`）、`app/runtime/stream_reply.py`、
>    `app/runtime/turn_stream.py`、`tests/test_decision_streaming.py`、
>    `tests/test_turn_stream_delivery.py` ——
>    **按 diff 内容判定：既不是人格线改的，也不在记忆线自己的清单里**（见下面那段清单），
>    即存在**第三条工作线**（流式/提前送达）。**在它被命名之前，任何"两方划分"都不完整**；
>    尤其 `app/runtime/**` 名义上归人格线，但这条线此刻正在其中写代码。
>
> ### 三处共享面的契约（人格线 ↔ 记忆线，2026-09-12）
>
> 出处：`docs/personality-memory-boundary-audit.md`。这三处不是"谁越界"，是**结构上天然共用**，
> 所以规则是"改之前跑什么"，不是"谁不能碰"：
>
> | 共享面 | 记忆线用它做 | 人格/表演侧用它做 | 改动前后的必跑项 |
> |---|---|---|---|
> | `app/memory/embedder.py` | 检索、键回填 | 情绪原型闸门 + **残留 idle tint** | `python scripts/personality_report.py`；前端 `residue-idle-tint.test.ts` |
> | `app/memory/prototypes.py` | —— | 档 3 情绪二次意见（实测走不到）+ **残留匹配（活的）** | 同上；**删/改签名前先 `rg app/runtime frontend/src`** |
> | `memory.db` 的 `character_states` / `logs` | store 拥有并负责迁移 | 人格连续性（情绪/心情/CharacterSelf）、逐轮转录 | 迁移必须带**哨兵断言**（做法见审计文档 §8.3） |
>
> **第四处（2026-09-12 深夜补）：主动话题 ↔ 记忆笔记**——这是**唯一一条把两条线真正缝在一起**的接缝，
> 也是用户投诉"主动模式不关联上下文"的跨层根源：
> - 方向是**单向**的：`runtime.py:_on_initiative` → `InitiativeMemorySelector.select()` →
>   `store.list_memories(...)` **读他们写的笔记当话题**；用完在 `runtime.py:632` 用**他们的 API**
>   `mark_initiative_used` 写一个时间戳（**不碰他们的表结构**）。
> - **四个 `memory_type` 名（`open_loop`/`recent_state`/`episode`/`preference`）和三个 store 方法
>   （`list_memories`/`initiative_last_used`/`mark_initiative_used`）是人格侧硬编码的契约**。
>   2026-09-12 核查时**全部成立**，但那是自查、不是双方约定；记忆线的 `store.py`/`compiler.py` 还有
>   大量未提交改动在飞，**一改名那一层就静默不参与选择（不报错）**。
> - 守门：`tests/test_memory_contract.py`（代码侧断言 tier/API 仍在；有 `memory.db` 时再断言四个类型在库里），
>   负向验证过：把 `recent_state` 改名即红。
> - **未解决的跨层问题**：笔记的**生命周期**。实测有一条 `recent_state` 观察于 **08-13**、`active` 已 0，
>   仍被当"近期状态"取出；`open_loop` "等甜点到位再算"在 22:43 已被兑现、22:52 仍在催。
>   新鲜度过滤（我侧）只能拦"刚聊过"，**拦不住"过期/已兑现"**——那属于笔记写入端。
>   **归谁做，需要和记忆线约定。**
>
> ### 记忆线改过的确切文件清单（2026-09-12，用于消除误指）
>
> 背景：应要求把**整棵树**提交成了快照，并在 commit message 里标注"包含人格线未提交的改动，
> 未经评审"。副作用是外部只看 `git log` 会误判归属 ——
> `docs/personality-memory-boundary-audit.md` 据此写了"记忆线在改 `tts_step.py` /
> `stream_reply.py` / `turn_stream.py`"，**那三个不是记忆线改的**。
> 记忆线**真实改过**的 `app/` 文件如下（其余 `app/runtime/**`、`frontend/**` 均非记忆线）：
>
> - `app/memory/`：`store.py`、`retrieval.py`、`embedder.py`、`extractor.py`、`ticker.py`、
>   `compiler.py`、`prompts.py`、`arbitrator.py`、`merger.py`、`prototypes.py`、
>   `emotion_prototypes.py`、`lifecycle.py`、`reflection.py`；**删除** `reranker.py`
> - `app/bridge/server.py`（日志路由到 root + `%(name)s` 归因 + 第三方静音）
> - `app/runtime/steps/emotion_step.py`（**唯一边界越界**：情绪第三档兜底观测）
> - `scripts/`：`run_memory_eval.py`、`merge_duplicate_memories.py`、`eval_embedding_candidates.py`、
>   `replay_scenarios.py`、`assert_quality_gate.py`、`run_quality_gate.py`、
>   `calibrate_persona_judge.py`；**删除** 4 个 reranker 脚本
> - `tests/`：`test_memory_*.py`、`test_live_data_isolation.py`、`test_model_startup_prewarm.py`、
>   `conftest.py`、`scenarios/quality_gate.yaml`；**删除** `test_prototype_rerank.py`
> - `docs/`：`memory-personality-audit-2026-09-10.md`、本文件、`README.md`（记忆行过时描述）
> - 另：`.gitignore` 增加 `tmp/`（曾把 853 个 pytest 临时库扫进暂存区）

**给谁**：下一个接手「人格层」审计的对话/Agent。假设你对本项目零了解。
**写于**：2026-09-11，由「记忆层审计」那一轮交接而来；同日做过一轮**数字与行号复核**（见下）。
**记忆层参考**：`docs/memory-personality-audit-2026-09-10.md`（83,120 B，§0–§17，那一轮的完整方法与证据）。

**证据分级（先读这条）**
- 【本轮实测】：2026-09-11 在这台机器上重跑/重读了产出，命令与原始输出写在正文里。
- 【继承】：上一轮写下、本轮**未复测**，用之前请自己核（尤其日期久远的那几份）。
- 行号是【本轮实测】当次检出值。代码一动就漂，**引用前先 `Select-String` 确认**。

---

## 0. 一句话结论先说

**人格层不是荒地，但从来没有被"度量"过。**

【本轮实测】它已有的家底，精确到数字（别再沿用旧稿的"30 / 16"）：

| 资产 | 实测数字 | 出处 |
|---|---|---|
| 表演模块（`frontend/src/character/performance/`） | **28 个文件 = 22 模块 + 6 测试** | 目录清点 |
| 顶层角色模块（`frontend/src/character/*.ts`） | **46 个 = 26 模块 + 20 测试** | 目录清点 |
| 角色区测试文件（递归含 `live2d/`、`performance/`） | **30 个**；其中 **26 个**接进 npm 脚本（`test` + **`pretest`**，别只看 `test`） | 集合差集，见 §5.6 |
| 整套前端测试清单 | **48 个文件，0 失败，6 秒**（`test` 46 + `pretest` 2） | 逐文件循环，见 §10 |
| 后端 pytest | **993 passed / 30 skipped / 0 failed（82.3 s）** | `-p no:cacheprovider --basetemp=.tmp/bt-clean` |
| 表演/皮套相关文档 | **9 份**（不含本文件与上次的记忆层审计报告；不是旧稿说的"5 份"），互相重叠且**至少 3 份已过时** | 对账表见 §3.2 |
| 皮套能力档案 | `config/avatar_profiles/shirone.json`（12,499 B）+ 另 5 个皮套 | 目录清点 |

**缺的是**：① 一套可复现的**输出体验评测**；② 一份从**真实转录**里长出来的缺陷分类法；③ 一个人来**对账那 9 份互相重叠的文档**。

**本轮（2026-09-12）补上了第一块：** 这一层第一次有了可查的数字（`scripts/personality_report.py`，500 轮真实数据，见 §10.6），
也有了第一个**冻结输入 A/B 与一条落地的机制性修复**（见 §10.3）。
它量出的头号事实是——**问题不在表演层写得好不好，而在给它的控制信号是平的**：
`attention` 500/500 恒为 `user`、`energy` 76% 恰好 0.5、`intensity` 64% 恰好 0.5、
`contextTags` 86% 是死重、情绪 90% 挤在 4 个值上且 `love` 从未出现。
**LLM 的六个输出字段里只有 `emotion` 和 `behavior` 有真实方差** ——
再多的表演代码也只是在同一条扁平的信号上做插值。

---

## 1. 先反驳一句：「和记忆层一样操作」只对一半

上一轮我先提出"人格层照记忆层的做法来"，**用户反驳**，理由如下（这是本节的主内容，别改回去）：

| | 记忆层 | 人格层 |
|---|---|---|
| **真值** | 有客观靶子：某个事实**该不该被召回** → 能算 recall/MRR | **没有自动真值**：judge 只能是人（或**先经人工标定准确率**的 LLM-judge） |
| **快照** | 一个 SQLite 库（`data/memory/memory.db`：3180 条 `logs`、274 条 `memories`） | 产生一轮回复的**全部输入**：角色卡 + `pinned.md` + 编译记忆 + 情绪状态 + 表演策略 + 皮套参数 + 当轮上下文 |
| **失败可见性** | 缺漏/错配可从数据里抓出来 | 风格/一致性/连续性**在聚合指标里看不见**，只能读转录 |
| **改错代价** | 数据，可回滚，用户看不见 | **改的是"声音"，用户立刻感到**，而且**归因困难**（是 prompt？情绪映射？还是表演层？） |
| **能照搬的** | **真实数据优先**、`file:line` 证据、**一次只动一样 + 干净重启**、前后同口径计量、可开关 A/B、有据才删 | 同左 —— **只有这几条是通用的** |

**所以：能复现的不是"真值数字"，而是「冻结输入 + 盲测 A/B + 可判读 rubric」。**
任何给这一层报出的"分数"都必须标明是**谁按什么 rubric 打的**，不能伪装成测量。
**「召回率」那类指标在这一层根本不存在** —— 不要发明一个来交差。

顺带一条纪律：**一次只动一层**。人格层的回归极难归因，把 prompt、情绪映射、表演参数混在一批改，出事了你分不出是谁干的。

---

## 2. 范围：两条独立的线，用不同方法

| 线 | 位置（【本轮实测】确认存在） | 方法 |
|---|---|---|
| **A 语言人格** | `app/domain/character/*`、`app/runtime/{prompt_compiler,prompts,prompt_config,prompt_overrides,semantic_performance,character_intent,character_learning}.py`、`app/runtime/steps/{character_step,emotion_step}.py`、`app/memory/compiled/**`（`alice/`、`jingyu/`、`monika/` 三个角色目录） | 转录盲测 + rubric；改一层跑一次 |
| **B 表演人格** | `frontend/src/character/performance/**`（**22 模块 + 6 测试**）、`frontend/src/character/*.ts`（**26 模块 + 20 测试**）、`config/avatar_profiles/*.json`（6 个） | **已有 harness**：`performance-pipeline-harness.ts` + `performance-scenarios.test.ts`（18,052 B）跑确定性场景 |

**不要把 A 和 B 混着改。** A 的 bug 会伪装成 B 的 bug（例如"她反应慢"可能其实是 prompt 太长）。

---

## 3. 必读清单 + 那几份重叠文档的对账表

### 3.1 先读（按顺序）

| 文件 | 大小 / 日期 | 为什么 |
|---|---|---|
| `docs/memory-personality-audit-2026-09-10.md` | 83,120 B | 记忆层那一轮的**方法样板**：怎么用真实日志建立基线、怎么避免自证式度量。§16.3（:1255「我踩的四个坑」）、§8.3（:389 哨兵实验）必读 |
| `docs/performance-recipes-sop.md` | 12,706 B | 表演侧**当前有效**的 SOP：配方、场景、阈值、§7 防镜像漂移硬规则 |
| **`docs/live2d-liveliness-optimization-plan-2026-09-12.md`** | **23,423 B（2026-09-12 17:22，仍在更新）** | ⚠️ **表演侧另一条并行工作线的真机诊断计划**（作者自署"DSH 会话 deepseek-flash"）。它带着**本文件没有的真机账本**：空演率 **73.7%**（段级无 motionPlan）、intensity 中位 **0.500**、energy 恰 0.5 = **50%**、emotion 三值占 74%、语段中位 6.66s；并新增两处我没追的代码证据——`app/transport/emitter.py:99` 投影时 `key != "motionPlan"` 显式排除、`:119-120` 的回填条件恒假 ⇒ **前端收到的 motionPlan 恒 null**。它还指出探针是**假绿灯**（默认 prompt 自带逼表演指令 + 唯一身体断言量的是死通道）。**它是"待用户批准的计划"，未改代码。** |
| `app/runtime/prompt_compiler.py` | — | 语言人格的装配点（见 §6） |
| `frontend/src/character/performance-pipeline-harness.ts` | 295 行 | B 线的确定性入口（见 §6） |

> ⚠️ **引用是不对称的（2026-09-12 17:2x 本线收尾时才发现）**：上面那份 liveliness 计划把
> `docs/performance-visual-review-queue.md`（**本线产出**）列为前置阅读，正文多处引用"前一位 agent 的裁决/实测教训"（=本线），
> 而**本文件在发现它之前对它 0 引用**。⇒ **读它的数字去对账，别只读本文。** 两边的 intensity/energy 钉死率是在**不同窗口**上量的
> （它 177 轮 / 本线 487 轮），未对账。
>
> ⚠️ **知识还分散在第二个记忆库里**：`C:\Users\LENOVO\.zcode\cli\memories\projects\ai-<hash>\memory\`
> （含 `live2d-layer-review-2026-09-09.md`、`neuro-liveliness-benchmark.md`、`diagnostics-ground-truth-paths.md`），
> **与 dsh-memento 不是同一个库**。⇒ 本层的知识至少有三处落点：仓库文档、dsh-memento、zcode 记忆库。
> 只查一处就会漏（本文件这一节就是漏过一次的产物）。

### 3.2 对账表（这 9 份互相重叠，**文档不是证据**）

| 文档 | 大小| 自述日期/状态 | 还准吗（【本轮实测】读到的原文） | 对账动作 |
|---|---|---|---|---|
| `performance-recipes-sop.md` | 12.7 KB | 2026-09-06 | 当前 SOP，含 §7 防漂移硬规则 | **作为基准**；§4 有一句已被推翻（见 §5.6） |
| `PERFORMANCE_AUDIT.md` | 18.5 KB | **2026-07-28**，branch `2.4`，HEAD `831c16e` | **危险过时**：正文写"Bridge 服务器已在端口 **9528** 运行"，而现在桥端口是 **19206**（`config/services.json:53`）。它其实是**全栈 V3 审计**，不是表演层审计 | 降级为历史资料；**不要**当表演层现状依据 |
| `live2d-tuning-plan.md` | 5.5 KB | 2026-08-28 基线 + 2026-09-06 自勘误 | **文档自己声明**"数值不再是当前代码行为" | 只作历史基线；调参以 SOP + 代码为准 |
| `neuro-reference-review-2026-09.md` | 12.5 KB | 2026-09-02 + 09-06 落地注记 | 有"已落地/已撤回"注记；`naturalVAD` 表述已过时 | 读注记，逐条核代码 |
| `neuro-upgrade-plan-2026-09.md` | 14.8 KB | 2026-09-02 + 09-03 勘误 | 有多条**已撤回**（振幅 +30%、过渡 360→220ms） | 同上，别当已实现 |
| `motion-semantic-corpus.md` | 2.9 KB | 语料先行阶段 | 自述**"未接运行时"** | 别以为它在生产链上 |
| `live2d-axis-visibility-calibration-2026-09-08.md` | 5.8 KB | 2026-09-08 | 未复核 | 需要时再读 |
| `ELECTRON_PERFORMANCE_AUDIT.md` | 3.1 KB | 2026-08-13 | **结论已失效**：根因写 `electron/main.cjs:55 transparent: true`，而现码 `main.cjs:131-141` 已把 `transparent` 改成参数（默认 `false`，:139-140） | 过时；但"透明窗口 → GPU 软件回退"这个**机理**仍值得知道 |
| `acceptance-motion-curve.ps1` | 2.1 KB | — | **仍可用**：对录屏算模型区帧间差曲线，参考值 AVG 5–6 / 峰值 15–20 / 永不归零（与 MinikoMew 基线同管线） | §9 验收的**唯一现成同口径仪器**，B 线改完请用它 |

---

## 4. 建议的七步法

1. **先读真实转录，不要先读代码。** 数据源：
   - `data/memory/memory.db` → `logs` 表（3180 行：user 1591 / assistant 1589；列含 `role, content, character_id, turn_id, history_uid, metadata_json`），这是**逐轮真值**；
   - `logs/launches/<launch_id>/services/*.log`（bridge 为主；现有 62 个 launch 目录）。
   从转录里**列出让你觉得"不像她/不对"的具体片段**，每条记 `turn + 现象 + 你的判断`。
2. **从转录长出缺陷分类法**（不要从代码猜）。建议先建这几类，不够再加：
   自称/人称错乱 · 语气与情绪不一致（文本说难过、表情开心）· 称呼用户的方式漂移 ·
   宣称自己做不到/能做到（能力边界）· 重复上一轮说过的 · 长度失控 · 记忆引用错误（引用了不存在的事）·
   对未记住的事硬答（**已知未解，见 §7.2**）。
3. **冻结评测场景**：每类挑 3–5 个真实片段存成 fixture（输入 + 当时的全部输入块 + 当时的输出），
   **连同输入一起冻结**，否则下次跑不出可比结果。
4. **给每个场景写可判读 rubric**：不要写"像不像她"，要写可勾选的条目（如"没有出现第一人称错位"、"情绪词与
   `emotion` 值方向一致"、"未声称拥有视觉/实时信息"）。rubric 是这一层唯一的"度量"。
5. **建盲测 A/B 运行器**：同一输入跑改前/改后，**打乱顺序**后再给人看。若你先用 LLM-judge，
   **必须先用人工标注标定它**（算它和你的一致率），并把一致率写进结论。
6. **一次只动一层，跑 A/B，留转录对**。
7. **有据才删**：删任何东西前扫全仓引用（`app/` + `scripts/` + `tests/` + `frontend/src/`），
   并确认有回滚路径。

---

## 5. 已知的坑（直接复用，不要重踩）

### 5.1 绝对不要热改 `cordis.patch.yml`【继承】
用户被搞挂过两次界面（bridge-browser、ego-browser）。改配置要**干净重启**。

重启：`soulctl.cmd`（实测存在于仓库根：`ai/soulctl.cmd`，另有 `soulctl.vbs` / `scripts/soulctl.cjs`）。
**不要相信命令自报成功**，用四个证据验证【继承，本轮未复测】：
5 个端口就绪（`config/services.json`：`:40` 19201 / `:47` 19202 / `:33` 19203 / `:21` 19205 / `:53` 19206；
注意都是 `"dynamic_port": true` 且带 193xx/194xx 回退）、`http://127.0.0.1:19206/` 返回 200、
新 launch 日志里 `Traceback`/`Background memory task failed` 计数为 0、
**`__pycache__/*.pyc` 的 mtime 晚于对应 `.py`**（这条才算"活进程真的加载了新代码"）。

### 5.2 跑 pytest 的坑：0o700 目录 + 残留 basetemp（【本轮实测】，**最容易浪费半天**）

**现象**：`python -m pytest tests/` 在**受限（write-restricted）沙箱**里一开始就炸，
`INTERNALERROR` 堆栈落在 `tests/conftest.py:40 → _redirect_compiled_memory_base → store.py:378 db_path.parent.mkdir()`，
报 `PermissionError: [WinError 5]`，**一个用例都没收集到**。

**根因（已定位）**：`tempfile.mkdtemp()` 建目录时用 `mode=0o700`。受限沙箱的 token 过不了由此产生的
DACL —— **连创建它的进程自己都不能再访问那个目录**（`os.listdir` 同样 WinError 5）。
而 `tests/conftest.py:15` 正是用 `tempfile.TemporaryDirectory(prefix="soullink-pytest-")`，
所以 pytest 在 `pytest_configure` 阶段就死。pytest 自己的 `--basetemp` 也是 `Path.mkdir(mode=0o700)`，同样中招。
**在危险全权（danger-full-access）模式下本问题不存在**（同日复测 `mkdtemp` → 一切正常）。

**前人已经写过补丁，但它被埋在临时目录里**：
`.tmp/audit_pytest_plugin.py`（48 行，根因分析与本段一致，同时兜 `tempfile.mkdtemp` 与 `pathlib.Path.mkdir`）。
`.tmp/` 被 `ai/.gitignore:17` 忽略，**全仓没有任何文档引用它** —— 一次 `git clean` 就没了。
**这是本项目"两轮之间丢知识"的活标本**：能用的东西存在过，但没进交接文档。
→ **待你定夺**：把它从 `.tmp/` 提升到仓库内（如 `scripts/` 或 `tests/tools/`）并在本文登记。

**逐字可用的两条命令**：

```powershell
# 危险全权 / 非沙箱：干净跑，这是本文基线的来源
cd C:\Users\LENOVO\Desktop\c++\ai
D:\conda\python.exe -m pytest tests/ -q -p no:cacheprovider --basetemp=.tmp/bt-clean
# → 993 passed, 30 skipped, 7 warnings in 82.30s  (exit 0)

# 受限沙箱：必须先挂 ACL 兜底插件，否则上面那条直接 INTERNALERROR
$env:PYTHONPATH = "$PWD\.tmp"
D:\conda\python.exe -m pytest tests/ -q -p audit_pytest_plugin -p no:cacheprovider --basetemp=.tmp/bt-sbx
```

**残留 basetemp 会毒化后续运行【本轮实测】**：受限模式下建出的 basetemp 目录事后**删不掉**
（`Remove-Item -Recurse -Force` → 访问被拒绝）。已确认 `C:\Users\LENOVO\AppData\Local\Temp\pytest-of-LENOVO`
处于这种状态且**连危险全权模式也删不掉**（属于别的 SID）。只要不带显式 `--basetemp`，
pytest 就会去用它 → 每个用例 `ERROR at setup`（`PermissionError` 指向 `pytest-of-LENOVO`）。
**结论：永远显式传一个新鲜的 `--basetemp=.tmp/bt-<名字>`。**
顺带：`.tmp/` 下已经堆了 **70 个历史 `pytest-*` basetemp 目录**，谁接手谁顺手清一批。

另：`-p no:cacheprovider` 会让 `pytest.ini` 的 `cache_dir` 变成未知选项，产生一条
`PytestConfigWarning: Unknown config option: cache_dir`（只是 warning，不是错误）。

### 5.3 最容易静默破坏人格层的一件事：测试污染活数据
【继承】曾经有一套测试**删掉了活的编译记忆**（`data/memory/compiled/**`），而且有一条测试是靠**读活数据**才通过的。
现在 `tests/conftest.py` 里有守卫：`:15` 建临时运行目录、`:17-26` 重定向
`SOULLINK_TURN_TRACE_DB` / `MEMORY_DB_PATH` / `LLM_PROVIDERS_PATH`、
**`:40/:43-57` 把 `memory_compiler._BASE_DIR` 与 `emotion_prototypes._CACHE_DIR` 一同钉进临时目录**
（`:31-39` 的注释记着 2026-09-10 那次事故的完整经过：段文件被写成「（暂无）」）。

**任何新测试只要会写 `data/`、`config/characters/*/pinned.md`、`config/avatar_profiles/*`、`.tmp/` 之外的东西，
就必须先加同样的重定向守卫**，并留一条"哨兵"断言证明活文件没有被改（做法见记忆层审计 §8.3，`:389`）。

【本轮实测】活数据现状：`config/characters/` 下只有 `alice/`、`jingyu/`、`monika/`，
三份 `pinned.md` 全是 **0 字节**；`data/memory/compiled/alice/facts.md` 与 `monika/facts.md` 都只有 13 字节
（即「（暂无）」），只有 `jingyu/` 有实际内容。**别把"空"当成"坏了"，先去桥上确认是不是本来就没写。**

### 5.4 记忆层不是稳定 oracle
【继承】检索的**证据闸门**会给出"是"，但**总分是否越过 0.24 分数线**才决定一条记忆是否注入。
【本轮实测】这条分数线的代码位置是 `app/memory/store.py:1145`
（`if score < 0.24 and not pinned:`，:1138-1149 的注释解释了 pinned 行豁免的原因）。
分数受 `access_count`（熟悉度）影响 → 同一用例会在"通过/失败"之间摆动。
【本轮实测】`access_count` 的写点确实只有三处：`:1194`（正常自增 `+1`）、
`:1436-1454`（旧角色数据迁移，**是相加** `int(target)+int(row)`，见 `:1444`）、读点 `app/memory/retrieval.py:425`。
**全仓没有重置路径** —— 但实测出现过 7→1 的重置，**写入者仍未定位**。
结论：**别把记忆层的评测数字当成稳定常量**，也别用它给个案下"修好了"的断言。

### 5.5 皮套能力边界（用户明确纠正过，必须遵守）
皮套**没有骨骼**，动作空间在 PSD 分层时就锁死；关节弯折需要画师另画素材做参数切换，没画就不存在。
所以**动作词表必须从实际模型参数清单（`.cdi3/model3.json`）逐条枚举**，
禁止从人类动作直觉脑补；`config/avatar_profiles/shirone.json` 是当前主皮套的能力档案。
腿基本不存在（胸像构图）。表演 = 面部（眉/眼型/口型/脸红/视线）+ 头（XYZ）+ 整体身体（倾斜/呼吸/成套转身素材）三者组合。

### 5.6 前端测试：两个会让人得出错误结论的细节（【本轮实测】）

1. **npm 脚本的清单不全，11 个用例在静默失效。** 盘上有 **30** 个角色区测试文件，
   `test` + `pretest` 两个脚本合起来接了 **26** 个（2026-09-11 实现轮新接入了
   `vocabulary-coverage.test.ts`）。以下 4 个**只在盘上、永不参与任何 npm 脚本**，
   我逐个单独跑过，**全部通过**（合计 11 个用例）：

   | 未接线的测试文件 | 单独跑 |
   |---|---|
   | `frontend/src/character/expression-speech-mute.test.ts` | 2 passed |
   | `frontend/src/character/leak-arc.test.ts` | 4 passed |
   | `frontend/src/character/native-motion-fade.test.ts` | 1 passed |
   | `frontend/src/character/performance/ambient-handoff.test.ts` | 4 passed |

   ⚠️ **`pretest`（`package.json:9`）很容易漏读**：`presentation-ingress.test.ts` 就在里面，
   我第一轮只解析了 `scripts.test`，把它误判成第 5 个孤儿。**判断"某测试有没有被跑"要同时看两个脚本。**

   → **待你定夺**：把这 4 个加进 `test` 脚本（一行改动）。这也解释了 §10 前端基线为什么是 46（`test`）而不是 30 个角色区文件的全部。
2. **SOP §4（`performance-recipes-sop.md:117-119`）那句已经不准。** 它说
   「`--test-isolation=none` 传多个文件**只会执行第一个文件**（2026-09 实测），别用它跑全量」。
   【本轮实测·node v24.16.0】双文件单进程跑：`leak-arc`(4) + `lip-sync-controller`(1) = 报了 **tests 5 / pass 5**
   —— 两个文件**都跑了**，那句在该版本上不成立。
   但 SOP 给的做法本身没问题：受限终端下**逐文件独立进程**仍然是最稳的（`npm test` 的隔离语义），
   §10 用的就是它。**"单进程多文件"能不能用，先自己跑一次再下结论**——这正是本层"文档不是证据"的又一例。

### 5.7 分层框架（用户口述方向，代码现状**未验证**）
L0 永动层（呼吸/眨眼/物理，本地常跑，不依赖 LLM）/ L1 状态机层（离散状态 + 连续插值）/
L2 LLM 事件层（稀疏语义事件挂 TTS 句边界）。
**不是**模仿真人主播的逐帧连续控制。连续感来自 L0 常跑 + L2 稀疏踩点，不是让 LLM 输出更多指令。
（补充：真人主播是每帧连续决策的控制器；本项目是**离散 LLM 事件 + 自然状态机 + 程序动画**，
不该也不能模仿那种连续性。MinikoMew 的歌回视频只作学习参考，不是模仿目标。）

### 5.8 找引用**必须**用递归 ripgrep，不要用 PowerShell glob（⚠️ 这条是用一个假结论换来的）

**踩过的坑**：用 `Select-String -Path app/*.py,app/**/*.py -Pattern X` 找引用，
**Windows PowerShell 把 `**` 当作单层通配**，所以 `app/**/*.py` 只覆盖 `app/<一层>/…`，
**两层深的 `app/runtime/steps/` 根本没进扫描范围**。残缺的集合 + 0 命中 = 看起来像"零调用者"。

**代价（真实发生）**：据此写下"`classify_emotion` 在生产里零调用者、根本没接线"，
**还盖了「【本轮实测】复核成立」的章**，被另一个对话抄进交接文档并写进"不要做什么/待决"清单 ——
差一步就让下一个接手的人**有据删除一个生产里活着的模块**。详见 §7.1 的更正声明。

**规矩**：
1. 在 `app/` 下（以及任何多层目录里）找引用，**一律用本会话的 `grep` 工具（ripgrep）**，
   或 `rg --hidden -t py "X" app/`；**不要**用 `Select-String -Path .../**/...`。
2. "**零调用者 / 全仓无引用 / 日志命中 0 次**" 这类**否定性断言**最危险：它天生不可证伪，
   最容易在扫描范围残缺时被"证实"。**下这类结论前先证明扫描范围是全的**（打印命中的文件清单，
   或先用一个肯定存在的符号做阳性对照）。
3. **别给结论盖"复核成立"的章，除非你能复述那一枪是怎么打的**（哪条命令、扫了哪些路径、为什么覆盖完整）。

---

## 6. 两端的接缝（行号均为【本轮实测】）

### 6.1 A 语言人格

| 接缝 | 位置 |
|---|---|
| prompt 装配 | `app/runtime/prompt_compiler.py:81 compile()`、`:101 _assemble()`、`:111 append_system()`、**`:134-136` persona 注入**（`persona.prompt_context`） |
| 固定记忆 | `prompt_compiler.py:65 _load_pinned()` → `config/characters/{id}/pinned.md`（现仅 `alice`/`jingyu`/`monika`，且均为 0 字节） |
| 固定记忆管理 API | `app/bridge/server.py:237-247`（初始化/读取）、`:356-373`（`GET /api/pinned` :362、`POST /api/pinned` :369）、启动挂载 `:803-805` |
| 角色定义 | `config/characters/{id}/character.json`、`app/domain/character/persona.py`、`personality_profile.py`、`app/character/registry.py`【继承，未逐个复读】 |
| 情绪/心情 | `app/domain/character/{emotion,mood}.py`、`app/runtime/steps/emotion_step.py`【继承】 |
| 记忆注入 | `data/memory/compiled/{character}/{facts,longterm,today,week}.md` + `memory.md`（编译器 `app/memory/compiler.py`） |

### 6.2 B 表演人格

| 接缝 | 位置 |
|---|---|
| 确定性 harness | `frontend/src/character/performance-pipeline-harness.ts`：`PROFILE_NAME = 'shirone'`（**:39**）、固定种子 `SCENARIO_STYLE_SEED = 20260903`（**:44**）、`loadShippedPreset()`（:82）、`runScenario()`（:91） |
| 场景与不变量 | `frontend/src/character/performance-scenarios.test.ts`（18,052 B）；阈值标定工具 `scripts/scenario-metrics.mjs` |
| 能力边界 | `frontend/src/character/AvatarCapabilityProfile.ts` + `config/avatar_profiles/shirone.json`（另有 5 个皮套档案） |
| 既有单测 | 角色区盘上 **29** 个，其中 **24** 个接入清单（缺的 5 个见 §5.6） |
| **防镜像漂移（硬规则）** | `docs/performance-recipes-sop.md:198-211`：harness 的每帧接线是**手工镜像** `controllers.ts` 的动画帧循环（SOP 写作"≈1090-1303"；实测 Step 锚点为 `:1158` Step1 / `:1267` Step2 / `:1281` Step3 / `:1296` Step4 / `:1354` Step5，`onActivityChange` 在 `:671`）。**改任一侧必须在同一次 commit 里对照另一侧**，共享逻辑一律抽成生产模块两边 import（如 `performance/activity-entries.ts` 的 `enterThinking`），**禁止复制**。已知真实案例：`releaseState` 只收裸 turnId，harness 曾传带前缀的 owner 导致"转换释放状态动作"静默空转——**场景照绿，行为已偏离生产** |

### 6.3 两端之间的桥（容易被忽略的一条）
`leak` 字段链路：LLM 输出 → `response_interpreter` 提取 → `live2d_step`/emitter 透传 →
前端 `runtime:character.intent` → `LeakArcScheduler` 定时弧（`performance-recipes-sop.md:190-196`）。
**`turn.failed`/`cancelled` 必须取消未触发的弧**，否则打断后闪过期表情脸——审查抓出过。

---

## 7. 两条已经诊断完、结论明确的事（别重复查）

> 原始证据在 `docs/memory-personality-audit-2026-09-10.md`：§17.1（`:1303`，含更正记录 `:1305`）、
> §17.2（`:1331`）、§17.3（`:1339`）。**注意 §17.1 是这一轮被更正的**（见下），引用前读它的更正记录。

### 7.1 情绪二次意见：**接线在，但第三档从未进入**（⚠️ 本条已更正，勿用旧结论）

> **更正声明（2026-09-11 深夜，由写 §7.1 原文的那一轮自己改）**：本节此前写"生产里根本没接线、
> `classify_emotion` 零调用者、复核成立" —— **那是错的**。请勿据此删除任何东西。
> **错因**：用 `Select-String -Path app/**/*.py` 扫引用 —— **PowerShell 把 `**` 当单层通配**，
> 漏掉了两层深的 `app/runtime/steps/`。
> **通用教训（已进 §5 的坑清单）：`app/` 下找引用请用递归 grep（ripgrep），不要用 PowerShell glob。**

**事实（ripgrep 复核）**：
- 线**在**：`app/runtime/steps/emotion_step.py:172`（导入）→ `:174`（`classify_emotion(text)`），
  定位是"关键词判 neutral 时的召回增强器"。
- 但**第三档从未进入**：三档解析 = LLM segments（`:141-143`，有 segments 即 return）→
  上游情绪（`:144-146`，非 neutral 即 return）→ 关键词+原型（`:158` 关键词扫描、`:170` 起才进档 3、
  `:174` 调原型）。
  `prototypes.py:28` 的 logger `memory.prototypes` 被 `bridge/server.py:312-315` **特意调到 INFO**
  （注释写明就是为了让 prototype votes 可见），且 `classify()` **连 abstain 分支都会打日志**
  （`prototypes.py:172-173` abstain、`:176-177` 采纳）——**全量日志 0 次** ⇒ `classify()` 从未被调用
  ⇒ 在生产里**档 1/2 一直供得上**，第三档是死的（不是没接线，是走不到）。
- ⚠️ **本段行号是"补观测"之后的值。** 那次未提交改动（`git diff --stat` = **23 insertions**：
  文件头 +7、档 3 前 +11、调用后 +5）把旧号整体推后，旧→新对照：
  `if ctx.segments:` :134→**:141**、`ctx.emotion != "neutral"` :137→**:144**、
  `_detect_emotion(text)` :151→**:158**、`classify_emotion` 调用 :156→**:174**。
  **旧稿与上一轮审计报告引用的都是旧号**；commit 之后请以 `rg -n classify_emotion app/` 为准。
- 新增的三个观测点：档 3 进入 `emotion_step.py:166-169`（`Emotion tier-3 fallback: …`）、
  二次意见采纳 `:177-180`（`Emotion second opinion: …`）、异常 `:181-183`。
- **两个文件别搞混**（我第一遍就读错了）：logger `memory.prototypes` 在
  **`app/memory/prototypes.py`**（`PrototypeClassifier` 实现在此，186 行）；
  而 `classify_emotion` 是 **`app/memory/emotion_prototypes.py:34`** 的薄包装（54 行，**自身无日志**，
  所以"它没打日志"永远不能证明"它没被调用"）。

**实验（裁定留还是删）**：LLM 当裁判，抽 150 条真实 assistant 回复（120 条有标）：
- 关键词表 `_detect_emotion` 与裁判一致 **32%**（≈碰运气）；
- 原型分类器**两道闸（cos≥0.60 且领先第二名≥0.05）在 1547 条真实回复里过 16 条 = 1.0%**，
  这 16 条标签**看起来全对**（`'又熬夜啦？注意身体，bug 明天再战'`→caring、`'呜哇…眼泪啪嗒啪嗒掉下来了'`→sad）。
→ **决定：保留，并补观测**（不删）。已加两条 INFO：第三档进入时一条、二次意见投票时一条。
（`emotion_step.py` 此前**连 logger 都没有**；新 logger 故意命名为 `memory.emotion_step`，
因为 bridge 只路由 `bridge*`/`memory*`。）
> ⚠️ 该命名**理由**基于 §7.1b 的旧结论 —— 见 §7.1b 的更正：root 已被路由到 INFO，
> 所以命名成什么都能看见。**命名不必改**（改了也无害），只是别再拿这条当理由。

### 7.1b 日志路由：**缺口已不存在**（⚠️ 本条已更正，勿据此动手）

> **更正（2026-09-12，实现轮实测）**：本节此前写"只把 `bridge*`/`memory*` 接到 INFO、
> 运行时主链路在生产日志里缺失" —— **那是修复前的状态**。与 §7.1 同一个坑：
> 读到了描述旧行为的注释，没往下读实现。

**现状（读码 + 全仓扫描验证）**：
- `bridge/server.py:331-339` **把 root 设成 INFO 并挂上同一个 handler**
  （`logging.getLogger().setLevel(logging.INFO)` + `addHandler(_ch)`），
  注释就写在这儿：*"Routing at the ROOT (rather than enumerating project logger names) means a
  new module cannot silently go dark again."* 第三方噪声在那段里被显式逐个静音（`:333-339` 的 `_noisy`）。
- 子 logger 都是 NOTSET，**继承 root 的 INFO**，所以 `app.runtime.*`、自命名 logger 全部可见。
- 【全仓实测】扫 `app/**/*.py` 的 `setLevel|propagate|disable|basicConfig`：
  **唯一**动日志级别的就是 `bridge/server.py` 那段，外加 `app/core/config.py:49-51` 给 uvicorn 的 dictConfig。
  **没有任何项目模块把自己弄暗** —— 所以 `runtime.presentation`、`decision_step` 这些名字不在任何白名单里也没关系。
- 反证：上一轮审计文档 §18.2 曾由它推出"主链路不可观测"，**该结论已在同一份文档 §18.4 被自己收回**。
  本节就是那个被收回的结论的二次传播。

**已加防退化锁**（`tests/test_logging_visibility.py`，3 例）：
root 必须路由在 INFO；**任何项目模块把级别抬到 INFO 以上、或 `propagate = False`（除 bridge 自己）→ 测试变红**；
深层 logger 的有效级别必须 ≤ INFO。**该锁已负向验证**：注入 `_l.setLevel(_l.WARNING)` 与 `setLevel(40)` 两种形式都能抓到
（第一版正则只认 `logging.WARNING` 字面量，被别名探针绕过 —— 已修）。

**剩下的不是代码问题**：`emotion_step` 的新 logger 命名为 `memory.emotion_step` 已无必要（root 已路由），
但改名字或不动都无害；**别再为"补日志路由"立项**。

### 7.2 仲裁：在跑，但此前完全不可观测（上一轮已补日志）
`app/memory/extractor.py:608` 导入、`:610` 调用 `arbitrate_new_facts`，但它的 stats
（`pairs/proposed/confirmed/rejected`）**从来没被打进日志** —— 全量日志 "arbitrat*" 命中 **0 次**，
所以"退休 0 次"无法区分"没有候选对 / 没提议 / 全被否决"。
上一轮已在 `extractor.py` 加了每次抽取周期一条 INFO。→ 下一轮抽取之后先**攒几天真实数据**，再判它有没有用。

### 7.3 口是心非（leak）通道：被两层吃掉，其中一层是**刻意设计**（2026-09-12 实测）

**实测（257 轮 completed，`scripts/personality_report.py` + 逐轮读文本）**：
- 台词含否认式吐槽的轮次 **70**，其中 `leak` 为 None 的 **61（87%）**；
- 最终 emotion 是复合 `surface>truth` 的轮次 **0（0.0%）**——而 prompt 为此花了**一条规则 + 一条专属 bullet + 四个示例里的两个**；
- `tsundere_leak_derived` 警告 **25** 轮，但真正产生 leak 的只有 **13** 轮（警告名夸大：`response_interpreter.py:85-90`
  在 `candidate_index is not None` 时就报警，哪怕后面根本没有正向段落可推导）。

**根因一（已修）**：`response_validator.py` 把 `pout>happy` 当成未知情绪 → 在 interpreter 拆分之前就改写成 `neutral`。
现已加 `_emotion_supported()`：复合形式是**受支持的协议形式**，两半都必须真实存在。

**根因二（已修）**：`response_interpreter.py` 只取 `from_llm_segment` 返回的 `.emotion` 写回段落，
**把 leak 那一半丢了**。现已把 `parsed_intent.leak` 写回 `cleaned["leak"]`；
同时修正 `emotion_not_supported` 的误报（原本把「复合被正确拆分」当成"不支持"）。

**没修、也不该由我修的那一层（刻意设计）**：`response_interpreter.py:83` 对任何
**标记词 + neutral/pout/angry** 的段落 `segment["leak"] = ""`，再由**后续正向段落**重新推导
（2026-09-05 的"root cure"，理由写在 `:51-54`：模型标签不可信）。
⇒ **所以本次修复只在不带标记词的复合情绪上生效**；最像口是心非的那些轮次，仍然是本地推导说了算。
这一条已锁成**特征测试**（`TestCompoundEmotionPath`），不是 bug、是决策——要改先读那段 docstring。

**重要边界（别过度解读这次修复）**：`_derive_tsundere_surface_and_leak` 的 docstring 记载，
上一轮**试过三种 prompt 形状**，结论是**这个模型根本不自发上报 leak**；257 轮 0 次复合与之吻合。
**所以这是一次"修好一条潜在通道"，不是"让 leak 开始触发"** —— 真正让 `LeakArcScheduler`
（2026-09-05 建的双情绪泄露弧机制）跑起来，仍然要靠 prompt 让模型配合，而**那属于改"声音"，必须走冻结输入 + 盲测 A/B**。

**纯人判部分（rubric 已写清，不是测量）**：我按"台词出现否认式吐槽但无复合情绪/leak"这条 rubric 读了 40 轮，
其中约 7 轮我判为明显口是心非却 `leak=None`（例：`turn_aee5553245ee42aa`「你是真记不住还是故意的」→ neutral；
`turn_9c589312f2eb46c2`「这么晚还不睡，是想让我陪你熬夜吗……早点休息啦，笨蛋」→ pout 无 leak）。
**判读者 = 我，标准 = 上面那条 rubric，样本 = 最近 40 条 completed（且该窗口以重复测试提示词为主，不代表自然对话）。**

### 7.4 顺带量到的风格事实（可判读，不下"好不好"的结论）
- 回复长度中位 **53 字**、p90 101 字；**只有 6.2%（16/257）超过 120 字** ⇒ prompt 规则 2（"1-2 句"）**基本被遵守**
  （我先前凭 3 个视觉轮次说"普遍超长"，**是错的**，已在总体数据上修正）；
- **24.1%（62/257）的回复以「哼，/又/哈？/欸/这还用问」之类开口** ⇒ 「先吐槽被问」是个高频开场形态。
  是"她的声音"还是"口头禅僵化"**只能由人判**，我给数不给判；
- 完全相同回复 **0 组**（没有逐字复读）；「本鲸鱼」15 轮、「白米饭」16 轮（内容重复主要来自用户重复提问）。

---

## 8. 不要做什么

1. **不要一次改多层**（见 §1）。
2. **不要把 LLM-judge 的分数当真值** —— 除非先用人工标注验证过它的一致率，并把一致率写进结论。
3. **不要从人类动作直觉脑补动作词表**（皮套无骨骼，见 §5.5）。
4. **不要照抄记忆层的"召回率"式指标** —— 这一层没有那个真值（见 §1）。
5. **不要在没读转录的情况下先改 prompt** —— 你会优化一个不存在的问题。
6. **不要相信那 9 份表演文档的现状描述** —— 先核代码/转录（§3.2 已标出 3 份过时的）。
7. **不要因为 pytest 在受限沙箱里炸就去改 `tests/conftest.py`** —— 那是环境问题，且 conftest 的守卫在保护活数据（见 §5.2 / §5.3）。
8. **不要把 §5.2 的沙箱现象当成"测试坏了"** —— 同一份代码在危险全权模式下 993 passed / 0 failed。

---

## 9. 验收模板（每条改动一行，写进本文件末尾的续表）

**口径铁律**：任何"分数"都必须写明**谁、按什么 rubric、在什么输入下**打的。写不出来的，不算验收。

| 日期 | 层（A/B） | 改了什么（file:line） | 冻结输入 | 判读方式（人/rubric/标定过的judge） | 结论 | 回滚路径 |
|---|---|---|---|---|---|---|
| | | | | | | |
| | | | | | | |
| | | | | | | |

B 线另有一条**客观**通道（不需要人判读）：
`pwsh -File docs/acceptance-motion-curve.ps1 -VideoPath <改前.mp4>` → 输出每 10 s 的 AVG/MAX 帧间差表，
参考值 **AVG 5–6 / 峰值 15–20 / 永不归零**；改后再录一份 **同机同窗口同分辨率** 的 after.mp4，两表并排。
这只能证"运动量没崩"，**证不了"像不像她"** —— 后者仍然只能靠人。

---

## 10. 交付给下一个对话的最短路径（含【本轮实测】基线）

1. 读 §3.1 的清单（至少 `memory-personality-audit-2026-09-10.md` + `performance-recipes-sop.md`）。
2. **跑基线确认环境健康**（两条都跑，先解决 §5.2 的 basetemp 问题）：
   ```powershell
   cd C:\Users\LENOVO\Desktop\c++\ai
   D:\conda\python.exe -m pytest tests/ -q -p no:cacheprovider --basetemp=.tmp/bt-clean
   # 2026-09-11 实测：993 passed, 30 skipped, 0 failed, 82.30s
   ```
   ```powershell
   cd frontend
   $list = ((Get-Content package.json -Raw | ConvertFrom-Json).scripts.test `
     -replace '^node --test --experimental-strip-types ','').Split(' ')
   $fail=@(); foreach ($f in $list) { node --experimental-strip-types $f *> $null
     if ($LASTEXITCODE -ne 0) { $fail += $f } }
   "total=$($list.Count) fail=$($fail.Count)"; $fail
   # 2026-09-11 实测：test 脚本 total=46 fail=0（6 秒）
   # ⚠️ 只解析 scripts.test 会漏掉 scripts.pretest（:9）——它另外跑 2 个文件，
   #    其中就有 src/character/performance/presentation-ingress.test.ts。
   #    两个脚本合起来才是真实清单：**total=48 fail=0**。我第一轮就漏读了 pretest。
   ```
   受限沙箱下 pytest 那条会 INTERNALERROR：加 `$env:PYTHONPATH="$PWD\.tmp"` 与 `-p audit_pytest_plugin`（§5.2）。
   若只得到 `992 passed / 1 failed`，且失败的是
   `tests/test_lifecycle_control.py::test_stalled_client_does_not_block_following_control_request`
   （堆栈落在 `multiprocessing/connection.py:742`），那是**沙箱拒 named pipe**，不是回归。
3. **先读现成的结构化 trace，不要先翻转录**：`python scripts/personality_report.py`
   （§10.6）。`data/runtime/turns.db` 早就在按轮记录全链路（上一轮审计 §18.4），
   `data/memory/memory.db` 的 `logs` 表（3180 行）是补充。**量的分母已经在那儿了。**
4. 挑**一类**缺陷，冻结 3–5 个场景，写 rubric，做第一次盲测 A/B。
5. 把结果按 §9 的表记下来，一次只推一类。

**别追求"全做完"。** 记忆层那一轮的教训是：**先量基线，再动手，改完同口径复测**；
而人格层连"口径"都还不存在 —— 所以第 3、4 步本身就是最大的产出。

### 10.1 待定夺（2026-09-12 更新）

> **本节之后的小节索引**（编号与写作顺序不完全一致，按主题读即可）：
> §10.3 示例数值=A/B 与已落地的修复 · §10.4 生产级离线 harness · §10.5 rubric+盲测工具 ·
> §10.6 仪器与锁总目录（最早那批）· §10.7 实现轮 6（attention 语义 / 词表单一真值 / 遥测落点）。

| # | 事项 | 现状证据 | 选项 |
|---|---|---|---|
| 1 | 4 个表演测试文件未接入任何 npm 脚本 | **已解决（已接线）**；保留此条仅为历史：见 §5.6.1 | ✅ 已加进 `test` 脚本 |
| 2 | 沙箱 pytest 兜底插件埋在 gitignore 的 `.tmp/` 里 | **已解决**：已提升为 `scripts/sandbox_pytest_plugin.py`（已验证 `-p` 可加载，§10.7） | ✅ |
| 3 | `PERFORMANCE_AUDIT.md` 过时且被误当表演层审计（端口 9528 vs 现 19206） | **已解决**：文件头已加过时横幅 | ✅ |
| 4 | **VAD 两套标定，哪套是准的？** | 后端 `character_intent.EMOTION_VAD` 与前端 `VADState.VAD_PRESETS` **覆盖同样 23 个情绪、但 63/69 个格子数值不同**（angry.dominance 0.25 vs 0.68、blank.arousal −0.30 vs −0.72…）。生产里后端赢：`naturalVAD` 由 :95 下发，`controllers.ts:802-803` 覆盖 `:790 setEmotion()` 刚写入的前端值 ⇒ **前端那张是 fallback，只在 naturalVAD 缺席时生效** | ① 认后端为唯一真值、删前端表（会在 fallback 路径改变行为）；② 让前端表数值与后端一致（同①但更温和）；③ 明确记录"两套并存"不做（**本轮选此项**，因为强行统一=替你们选一套标定，那是发明真值）。**锁**：键集已单一真值（§10.7），数值分歧已显式记录 |
| 5 | **`attention` 字段要不要从 LLM 协议里删掉？** | LLM 侧该字段 500/500 恒为 `user`；而 `AttentionController` 里 `user` 与 `neutral` **完全等价**（都是权重 0 的"交还"，`AttentionController.ts:38/42`），真正有效的 `away`/`screen` 已由本地确定性地产生（thinking 活动 `activity-entries.ts:16`、`InteractionPerformancePolicy`）。**本轮决定：不动**，见 §10.7 | 删字段（协议瘦身，像 2026-09-05 删 `naturalVAD` 那样）／保留但明确它是"装饰性"的（**本轮选此项**） |
| 6 | **`intensity` 要不要松？（诊断已完成）** | §10.8：模型是**贴档位边界**取值——0.5 之所以成磁铁，因为它是"clearly felt but controlled"那档的**下界**；候选修法能把"恰 0.5"降到 **0%**，但范围仍只有 **0.35–0.55**（磁铁挪到 0.55），高档位一次没用 | ① **接受 0.5 为默认**（对陪伴型角色，"克制"可能本来就是对的，而被违反的那条规则未必是好规则）② 落地候选修法（改的是她的可见强度，需你看）③ 重新设计该字段（如改成相对档位而非绝对数值）。**没定之前不落地** |

（原第 4 项「SOP §4 关于 `--test-isolation=none` 的说法」已实测推翻，记录在 §5.6.2。）

### 10.3 示例数值是**被复制的真锚点**：冻结输入 A/B + 一条已落地的修复

**假设（静态计数得出）**：`_output_protocol` 的四个示例里，`energy` 全是 `0.5`、`attention` 全是 `"user"`；
`attention` 在整个协议里出现 7 次、**7 次都在示例里、零条规则**；`intensity` 反而有一条专门的档位规则。
实测集中度与之吻合：attention 500/500、energy 76%、intensity 64% **⇒ 模型锚在示例字面量上，而不是散文规则上。**

**实验（`.tmp/ab-example-energy.py`，冻结输入 A/B）**：
- 输入 = **10 条真实用户消息**（从 `turns.db` 取，非视觉轮，冻结进 `.tmp/ab-frozen-inputs.json`，两臂同一份）；
- **唯一变量** = 四个示例里的 `energy` 数值（改成与各自情境相符的值）；`intensity`/`attention` **作对照，一字未动**；
- 两臂交错调用同一个 provider（`tokenrhythm/ deepseek-flash`，temperature 0.5），共 20 次调用、0 失败；
- 脚本自带**"只改了 energy"的机械校验**（把所有 `"energy":<num>` 抹平后比较全文）。

| 臂 | 段数 | energy 恰为 0.5 | 不同取值数 | 范围 | mean |
|---|---|---|---|---|---|
| A（现状） | 16 | **62%** | 3 | 0.40–0.60 | 0.49 |
| B（只改示例数值） | 17 | **29%** | **6** | 0.35–0.70 | 0.51 |

对照字段：intensity 62% vs 65%、attention 16/16 vs 17/17 全为 `user` ⇒ **只散开了方差、没搬动均值**，且能归因到那一处改动。

**已落地**：`prompt_compiler.py` 第 10 条示例的 `energy` 改成 `0.7 / 0.35 / 0.4 / 0.65`（示例里现为 5 个不同取值），
`intensity` 与 `attention` 保持原样，并把上面的证据写进代码注释（"模型锚示例字面量，KEEP THESE VALUES DISTINCT"）。
**锁**：`tests/test_personality_vocabulary.py::TestExampleValuesAreTheRealAnchor`
——示例 energy 若被压回常量 → 测试红；同时把"attention 仍全为 user"锁成**特征**（未处理，需单独 A/B + 一个"attention 到底该表达什么"的决定）。

**一个反直觉的副产物（重要）**：两臂都产出了复合情绪 `pout>happy`（A **6/16**、B **5/17** 段），
**而生产 257 轮是 0 次** ⇒ 强烈暗示**生产里模型本来就在发复合情绪，只是被 §7.3 修掉的 validator 缺陷吃成了 `neutral`**。
（本实验的系统提示只有 persona + 协议，没有生产的内存/历史块，所以不能直接外推。）
**验证办法**：重启后看 trace 里的 `emotion_coerced` 计数与新出现的复合 `emotion`。

**这次实验的诚实边界**：n=10×2 是**试点**不是定论；只测了 `energy` 一个字段；文本质量**由人判**——
两臂原文逐条存在 `.tmp/ab-raw.json`（也摘在 `.tmp/ab-result.md`），**脚本不判"像不像她"**。

### 10.4 生产级离线 harness：把"试点"升级成能归因的仪器（2026-09-12）

**它是什么**：`.tmp/ab-offline.py` —— 走**生产同一条入口** `CharacterRuntime.handle_turn`，
真 PromptCompiler → 真 provider → 真 ResponseValidator/Interpreter → 真 TurnRecorder，
**不需要重启应用**。三点安全设计（照抄 conftest 的活数据守卫）：导入 app 之前重定向
`MEMORY_DB_PATH`/`SOULLINK_TURN_TRACE_DB`；重新钉住 `compiler._BASE_DIR` 与 `emotion_prototypes._CACHE_DIR`；
**每臂独立进程 + 独立沙箱目录**，状态不串。另外给 provider 挂了 **raw spy**，记录**模型原始字段**——
管线里的值分不出"模型没发"和"发了被吃掉"，这个区分就是本题的全部。

**结果一：示例数值就是锚点（测的是模型原始输出，比管线后更干净）**

| 指标（**模型原始**） | flat（示例全 0.5） | landed（示例 5 个取值） |
|---|---|---|
| energy 恰为 0.5 | **12/14 = 86%** | **3/14 = 21%** |
| energy 不同取值 | 2（0.40/0.50） | 6（0.35–0.60） |
| 每轮 `performance.energy` 恰 0.5 | 6/8 = 75% | 2/8 = 25% |

（landed 臂跑过两次独立运行：energy 钉死率 7% 与 21%——**都比 flat 的 86% 低一个量级**，
但**单次运行的绝对数会飘**，n=14 段。这就是为什么只能看同条件下的对比，不能引用单点。）
86% / 75% 与生产实测的 **76%** 高度吻合 ⇒ 这一项的生态效度很好。**两个独立 harness（精简版 62%→29%、
生产级 86%→21%）指向同一结论。**

**结果二：生产 0/257 的复合情绪，是 validator 吃掉的（1:1:1 直接证据）**

在同一 harness 里装回**修复前**的 `_emotion_supported`，同一次运行内：

| | raw（模型原始） | post（管线后） | 警告 |
|---|---|---|---|
| 复合情绪 `pout>happy` | **1 段** | **0 段** | `emotion_coerced:` **恰好 1 次** |

而**修复后**（landed 臂）：raw 复合情绪 **5/14 段** → post 复合 0 段（被 interpreter **按设计**拆成
surface+leak），且 `emotion_coerced` **0 次**。
⇒ **模型在真提示下一直在发复合情绪（每次运行 1–5 段 / 14，约 7–36%），修复前每发一次就被改写一次。**
所以 §7.3 那处修复**不是"修潜在通道"，而是修一个正在生效的缺陷**——生产的 `LeakArcScheduler` 从此才第一次可能收到模型的信号。

**结果三（顺带）：attention 仍然是常量**：两臂 13/13、10/10 全为 `user`（有特征测试标注，未动）。

**它的边界（必须一起说）**：harness 的**代码路径是生产级的，上下文不是**（没有长期记忆/角色历史，
输入是 8 轮连着的短提示）。实测它的 leak 率 38% vs 生产 2.6%（**15 倍**）⇒
**绝对率不可外推，只有同条件的 A/B 对比可外推**。

### 10.5 判读工具：rubric + 盲测（这一层唯一缺的那块）

- `docs/personality-rubric.md`：**可填表**。客观项 O1–O6（语言锁定/长度/无舞台提示/不自称 AI/不越界声称/
  未默认 energy）+ 内容项 C1–C9（人设/情绪同向/口是心非有落地/行为一致/不重复/记忆真实/称呼稳定/开场不僵化/我愿意继续聊），
  每项都要写原文证据。**开头强制填「口径铁律」**（判读者/日期/rubric 版本/输入来源/n）。
- `scripts/personality_blind.py`：把两臂**逐组独立打乱**并匿名成 X/Y，生成
  ①给人看的盲测表 ②**判完才能开的 key**；并把客观项预填成**线索**（不是判决）。
- 测试 `tests/test_personality_blind.py`（8 例）里最要紧的一条是**匿名性**：
  **这张表里绝不能出现臂名**。这条断言第一次运行就抓到一处真泄漏——我在"全部判完后"的说明里
  写了"把 X/Y 还原成 flat / landed"，**直接把答案印在了盲测表上**。

### 10.6 仪器与锁总目录（实现轮 1–2）—— 以及它第一次量出的东西

**新增（都已接入并全绿）**

| 产物 | 作用 | 落点 |
|---|---|---|
| `scripts/personality_report.py` | 把 `turns.db` 的按轮 trace 聚合成仪表盘：情绪分布/从未出现的情绪、leak 命中率、behavior 覆盖、**情绪来源（模型 vs 正则兜底）**、contextTags 分层（白名单/后端注入/惰性）、energy·intensity 直方图、分段数、warnings | 只读；`--json` 可机读（`build_payload()` 有测试） |
| `tests/test_personality_vocabulary.py`（15 用例） | tag 词表单一真值 + 越界计数 + 后端系统 tag 不被误报为模型输出 + 每个模型 `prompt_emotions` 必须存在于 `EMOTIONS` + **静默降级计数**（emotion/behavior/attention）+ **报告脚本自身的口径测试** | 后端 |
| `tests/test_logging_visibility.py`（3 用例） | root 必须路由在 INFO；项目模块不得自我静音（抬级别 / `propagate=False`）；深层 logger 有效级别 ≤ INFO | 后端，**已负向验证** |
| `frontend/src/character/vocabulary-coverage.test.ts`（3 用例） | 每模型「能发就能渲染」：合并后的脸表 ⊇ `prompt_emotions`；posture/beats/idleTint 覆盖**只许缩不许涨** | 前端，已进 `package.json`，**已负向验证** |
| `CONTEXT_TAGS` / `SYSTEM_CONTEXT_TAGS`（`character_intent.py`） | tag 词表的单一真值；prompt 由它渲染（**逐字节一致，零行为改变**） | 后端 |
| `context_tags_unrecognized:<n>`（`response_interpreter.py`） | 把"模型发了 89 个没用的 tag"从不可见变成可查；**每轮聚合成一条**（飞行记录只留前 20 条 warning） | 后端 → trace |
| `emotion_coerced:<n>` / `behavior_coerced:<n>`（`response_validator.py` + `decision_step.py`） | validator 会把未知情绪→neutral、未知或 `idle` 行为→`speak` **且一声不响**；trace 只记结果，所以此前无法区分"模型没发"和"发了被丢掉" | 后端 → trace |
| `attention_coerced:<n>`（`response_interpreter.py`） | `attention` 是唯一没被 validator 动的字段，仍在原样可见；实测 500/500 全是 `user` —— 这个计数是唯一能区分"模型永远说 user"和"模型的选择被丢了"的手段 | 后端 → trace |

**负向验证（这类守卫必须做，否则是假绿）**：给 `live2d_models.json` 注入 `blushing`
→ 前端锁报 `shirone: no face for blushing` + 三条 `undeclared gap`；
注入错字 `blushng` → 后端锁报"not in EMOTIONS and would be dropped silently"；还原即绿。
**这个过程当场抓出我自己的一个真洞**：`Array.filter(probe)` 里探针返回 `[]` 也是 truthy，
导致 posture/beats 两行**永远不会报缺口**（vacuous green）—— 已修成返回布尔值。

**它第一次量出来的真实数字（500 轮，2026-08-23 → 09-11）**

| 结论 | 数字 | 含义 |
|---|---|---|
| 情绪高度塌缩 | neutral **53.6%**；playful 16.2% / pout 11.8% / happy 8.4% = 前四名占 **90%**；**`love` 从未出现**（11 个 prompt 情绪只活了 10 个） | 精心写的 11 情绪分类法在实践中退化成 4 个 |
| **energy 被钉死** | **381/500 = 76% 恰好 0.5**；0.2-0.3 只有 9 轮、0.8-0.9 只有 5 轮 | prompt 明写"先选档位、不要每轮同一数值"，模型没照做；而 energy 直接驱动动作概率与表情强度 ⇒ **她的活力被钉在中间档** |
| intensity 同样 | 319/500 = 64% 恰好 0.5 | 同上 |
| **attention 是常量** | `attention` = `user` 在 **500/500** 轮 | 六个 LLM 输出字段里，`attention` 从未变过 —— 视线/注意力这个维度在生产里等于没有 |
| behavior 从不被静默降级 | behavior 为空的轮次 **0/500** | 所以「behavior/attention 静默 coerce」是**理论路径，实测不触发** → 我**没有**为它加计数（有据才加）。真正需要计数的是 tag（见下） |
| 情绪有 10.6% 是正则猜的 | 53 轮走 `response_validator` 兜底，其中 **39 轮落到 neutral** | 这 53 轮的 emotion/behavior 由关键词表决定，不是模型 |
| 口是心非很少 | leak 命中 **13/500 = 2.6%**（另有后端自行推导 25 轮） | prompt 在这上面花了很多字，实际极少触发 |
| **contextTags 86% 是死重** | 97 个不同 tag、356 次命中，白名单内只有 **49 次（13.8%）**；后端注入 182 次；**惰性 125 次、89 个不同**，含中文（`深夜`/`傲娇`/`关怀`…）——而 prompt 明写"非白名单（含中文）会被忽略" | **模型不遵守这条指令**；这 89 个 tag 对表演零影响，且此前无人计数 |
| behavior | 13 个里只用了 10 个；`idle`/`listen`/`think` 从未被选 | |

**我上一轮的结论也要修正**：我在报告里说过"这一层的行为从来没被记录下来"——**错的**。
`turn_recorder.py:214-320`（`_project`，schemaVersion 3）一直在写全链路 trace，
上一轮审计文档 §18.4 早就写明了。**缺的不是记录，是读记录的人**——本轮补上了。
（同一轮我还差点报两个不存在的缺口：shirone 的"情绪没脸"和"Design_genius_White 脸表为空"，
都被实测否定：前者差集为空，后者是 `controllers.ts:346-347` 的合并顺序把空 profile 变成了无害的 override。）

---

### 10.7 实现轮 6：attention 语义落实、词表单一真值、遥测落点（2026-09-12）

**① `attention` 字段：读清语义后决定「不动」，并把语义锁成测试**
`AttentionController.ts:38/42`：`ownsAttention = (target === 'screen' || 'away')`，
权重只有 0/1 两种 —— **`user` 与 `neutral` 完全等价，都是"把视线交还给指针追踪"**。
`away` 是一次有界回眸（head.x ±4.2°、eye.x ±0.3°，**每次进入镜像换边**，起落速率 2.6 避免甩头），
`screen` 是居中注视。而这两个"有效值"**本地已经在确定性地产出**：`thinking` 活动
（`activity-entries.ts:16`，2400ms）+ `InteractionPerformancePolicy`（inactivity→away、scene→neutral）。
⇒ LLM 那个恒为 `user` 的字段**等于默认值、不改变任何东西**。
**决定：本轮不动**（把字段加进 prompt 规则反而会与 L0/L1 争夺视线所有权，撞上 §1 的"别让 LLM 指挥逐帧"）。
**锁**：`frontend/src/character/attention-semantics.test.ts`（5 例）——
`user ≡ neutral`、只有 `away`/`screen` 拥有注意力、回眸镜像换边、`screen` 居中、到期**滑出而非瞬回**。
**留下的选项**（§10.1 第 5 项）：把该字段从 LLM 协议里删掉（像 2026-09-05 删 `naturalVAD` 那样）。

**② 情绪词表的单一真值 = 集合，不是数值**
- 新增 `config/emotion_vocabulary.json`（由 `EMOTION_VAD`/`EMOTIONS` 生成，23 条），
  **后端**测试断言 `EMOTIONS` 与它相等；**前端**测试断言 `VAD_PRESETS` 的键集与它相等。
  **双向负向验证**：从文件里删掉 `love` → 后端报"disagree"、前端报"missing an emotion the backend can emit"；还原即绿。
- **数值故意没有统一**：后端 `EMOTION_VAD` 与前端 `VAD_PRESETS` 覆盖同样 23 个情绪，
  但 **63/69 个格子数值不同**（两套独立标定）。强行统一 = 替人挑一套标定 = 发明真值，
  所以只**显式记录分歧**并把"哪套是准的"放进 §10.1 第 4 项。
  （生产里后端赢：`naturalVAD` 覆盖 `controllers.ts:790 setEmotion()` 刚写的值 ⇒ 前端那张是 fallback。）

**③ 遥测落点：给两条 0 订阅方的流装上消费者**
`frontend/src/ui/telemetry-sink.ts`（6 例测试）：有界环形缓冲（400 行）+ 查询 API，
同时订阅 `character:runtime-telemetry`（6 处发射）与后端中继的 `runtime:telemetry.batch`；
`expressionFallbacks()` 就是"为什么这个表情没出来"的入口（`metadata.reason` / `requested`→`resolved` / `model`）。
在 `main.tsx` 渲染前安装，并挂到 `window.__personalityTelemetry` 供 devtools 直接查：
```js
__personalityTelemetry.snapshot()          // 原始行
__personalityTelemetry.lines(30)           // 可读行
__personalityTelemetry.expressionFallbacks()
```
⚠️ **这两处前端改动要 `npm run build` 才会在你运行中的应用里生效**——本轮**没有部署**（不改你正在跑的 dist）。
测试：`frontend/src/ui/telemetry-sink.test.ts` 已进 `package.json`。

**同轮验证**：pytest **1033 passed / 30 skipped / 0 failed**；前端 **55 文件 0 失败**；`tsc --noEmit` exit 0。

### 10.8 `intensity` 为什么钉在 0.5：**模型贴着档位边界取值**（2026-09-12 诊断）

**背景**：生产 487 轮里 `intensity` 恰为 0.5 占 **66%**。上一版解释（"示例是锚点"）**对 intensity 不成立**——
因为示例 intensity 本来就有多值（`0.6/0.4/0.5/0.6/0.4/0.4`）。**这个推断是错的，本实验纠正了它。**

**方法**：把 harness 改成**可注册的变换臂**（`scripts/personality_ab.py --arm <名字>`），
每个臂只改一处，并新增 `tests/test_personality_ab_arms.py` **把"一次只动一样"变成机器强制**
（断言每个臂只允许改它声明的区域）。四臂 × 6 输入（真 LLM、独立沙箱、raw spy）：

| 臂 | 只改什么 | 每轮 intensity 恰 0.5 | 段级 raw | 不同取值 | 范围 |
|---|---|---|---|---|---|
| landed（对照） | —— | 83% | 50% | 3 | 0.40–0.50 |
| **intensity-bands** | 档位边界挪开 0.5（0.5–0.6→0.55–0.7…） | **33%** | 28.6% | 4 | 0.40–**0.55** |
| template-intensity | 规则区 schema 模板 `0.5→0.6` | 67% | 70% | 4 | 0.40–0.60 |
| **flat-intensity** | 示例 intensity 全压成 0.5 | **100%** | **100%** | **1** | 0.50–0.50 |
| intensity-fix（候选修法） | 档位挪开 **+** 示例值挪进新档位 | **0%** | 0% | 3 | 0.35–0.55 |

**结论（三条）**
1. **两个原因都成立，而且是叠加的**：示例定窄区间（压平后输出**只剩 0.5 一个值**），档位边界定"停在哪"（挪开边界 → 83%→33%）。
2. **模型是贴着档位边界取值的**：候选修法把 0.5 的磁铁挪走（0% 恰 0.5），但输出范围仍在 **0.35–0.55**，
   而 0.35 / 0.55 **正是新档位的两个边界**，高档位（0.85–1.0）一次没用。
   ⇒ **"0% 钉死"是指标上的胜利，不是行为上的丰富**——换了个数而已。**别把指标当目标。**
3. **schema 模板没有效果**（67%/70% 在噪声内，范围只多了一个 0.60）⇒ 不值得为它改 prompt。

**一个未受控的观察（必须记下）**：候选修法臂里 **energy 的钉死率也变成 0%**（对照 33%），
而 energy 的示例文本在该臂里**逐字节未变**（有机器断言保证）。所以要么是模型层面的 energy/intensity 耦合，
要么是 n=6 的噪声。**未复测，不要当结论。**

**建议：暂不落地**。理由：① 它改的是她的可见强度；② 收益只是"不再恰好 0.5"，信号仍然窄（3 个取值）；
③ **而且"默认 0.5 = clearly felt but controlled"可能本来就是对的**——对陪伴型角色，情绪强度克制的默认值
未必是缺陷；prompt 里那句"do not default to the same value every turn"被违反了，但**违反的规则未必是好规则**。
这条已进 `docs/performance-visual-review-queue.md` 等你定。

### 10.9 intensity 第二轮：**杠杆是示例的跨度**，已落地（2026-09-12 晚）

第二轮的三个新臂（+ 同期重跑的对照）把"到底是什么封住了范围"拆开了：

| 臂 | 只改什么 | 段级 raw 恰 0.5 | 不同取值 | 范围 |
|---|---|---|---|---|
| landed（同期对照） | —— | **63.6%** | 3 | 0.40–0.50 |
| `intensity-spread-examples` | 只把示例值摊开到 `0.85/0.2/0.55/0.9/0.25/0.3` | **20%** | **7** | 0.40–0.70 |
| `intensity-no-bands` | **删掉档位数字**（保留"先选再写"） | 50% | 3 | 0.40–0.55 |
| `intensity-relative` | 档位换成**相对说法** | 54.5% | **2** | 0.40–0.50 |
| `intensity-spread-plausible`（**已落地**） | 摊开示例，但每个值都由该示例自己的文本证成 | **16.7%** | **6** | **0.30–0.60** |

**结论**：① **杠杆是示例的跨度**，不是档位——删掉档位数字只降到 50%，换成相对说法甚至更窄（54.5% / 2 个取值）；
② 上一轮"档位边界是磁铁"仍然成立（它决定值**停在哪**），但**只挪边界而不摊示例，范围不会变宽**。

**已落地**：`prompt_compiler.py` 的示例 intensity 改为 `0.65/0.25/0.45/0.7/0.35/0.6`
（只动示例区那 6 个字面量；档位文本、schema 模板、energy 示例**一字未动**——落地脚本逐字断言"落的值 == 实测臂的值"）。
**锁**：`TestExampleValuesAreTheRealAnchor::test_examples_demonstrate_a_range_of_intensity`
（≥5 个不同取值、最多 1 个 0.5，防它再被压平）。

**落地让两个实验臂失效，已退役**（是决定，不是遗漏）：`intensity-spread-plausible` 落地后变成**恒等变换**
（作用域守卫正确地判它"什么都没改"）；`intensity-fix` 的示例映射是针对**落盘前**的旧值写的，已不再符合它的名字。
两者保留函数体与说明、从 `ARMS` 移除，并有一条测试记录这次交接（`test_landed_examples_are_pinned_by_the_vocabulary_test`）。

**诚实边界（必读）**：① 这是**改变她可见强度**的改动（`CharacterPerformancePolicy` 用它缩放动作概率与表情强度），
**没有人判过观感**——用户已明确说盲测"太复杂"，所以这条**只做到了机制层通过**；
② 示例里的 `0.65/0.7` 略**超出**档位文本声明的 `0.5-0.6` 那一档（模型实际发出的范围 0.30–0.60 仍在带内）；
③ n=6 轮/臂、每臂 10–12 段、单次运行，**未复测**；④ 要**重启**才生效。
→ 已进 `docs/performance-visual-review-queue.md` 第 8 条，等你的眼睛。

### 10.10 判据自纠：`emotion_text_contradiction` 的 68% 是**我的词表误报**（2026-09-12 晚）

**触发**：intensity 落地后你聊了 5 轮，改后窗口里 `emotion_text_contradiction` 命中 **3/6 = 50%**（基线 7.5%）——
看着像"新改动把她的文本与表情搞矛盾了"。**逐条读原文后，三条全是我的词表在误报**：

| 时间 | emotion | 我判它矛盾的理由 | 她实际说的 | 真相 |
|---|---|---|---|---|
| 22:40 | pout | "文本偏正" | ……是答应了什么呀……还欠我一份亲手做的**甜点**吧？ | "**甜**点"是名词，被我当正面词 |
| 22:41 | pout | "文本偏正" | ……是认了那份亲手做的**甜点**，还是又在糊弄我 | 同上 |
| 22:43 | joyful | "文本偏负" | **哼**……不过你还记得我点的焦糖布丁，这份心意我先记着了 | "**哼**"是她的**口癖**；这轮正是口是心非在正常工作 |

**量化（全量 264 个有 segments 的轮次）**：`emotion_text_contradiction` 共 40 轮命中，其中
**27 轮（68%）含已知误报类** —— **23 轮**源于"哼"（它出现在 **101/264 = 38%** 的回复里）、**6 轮**源于"甜点/甜品"。

**修正**（`scripts/personality_checks.py`）：删掉裸 `甜`（保留 `好甜/太甜`）、`哼`、`才没有`/`才不`；
`tests/test_personality_checks.py` 为每个被删项加一条**负例**，防它们被重新加回。

**更正后的数：40 → 23（−42%）**。⚠️ 我原先在注释里写的"上限应为 13"是**错的**：
删掉一个负面词会让句子的**净极性翻号**，从而**制造新的命中**（40−27≠13）。
所以**残余的 23 仍是未核实的线索**，抽查里还有疑似误报（如 angry 轮里出现的"谢谢"）。
⇒ 那个"文本/表情矛盾 7.4%"应读作 **4.6%**（同口径），但**两个数都不能当她好坏的判决**，只能当**线索密度**。

**同窗口的生产硬数据**（22:37:50 重启后 6 轮，`--by-launch`）：energy 恰 0.5 **0/6**、intensity 恰 0.5 **0/6**、
`default_dials` **0**；intensity 按情绪分开（pout 0.6 / surprised 0.65 / joyful 0.8）。**n=6，只能说明方向与离线一致。**

**人类判读（第一条）**：判读者 = 用户；时间 2026-09-12 22:39–22:43；**看的是 22:37:50 重启版（含 `d8ccf7f`）**；
判据 = 主观一两句；n = 5 轮；结论 = **"还行"**。⇒ 它能说明"**没有明显坏掉**"，**不能**说明"更好"。

### 10.11 主动轮体检：**主因是上下文关联性——我一开始把优先级排错了**（2026-09-12 晚）

> ### ⚠️ 先读这段更正（用户纠正 + 我的方法论错误）
> 我最初把这一节写成"主因是节奏"，并先做了节奏那一刀。**用户直接指出：'节奏不是问题，是上下文关联性啊'——他是对的。**
> 我的错在于：**我自己在下面写明"字面接续这个指标失效、测不了关联性"，然后转头去做了唯一能测的那件（节奏）并排到第一**
> —— 这是我这整场一直在警告的"**把指标当目标**"，我自己踩了进去。
>
> **换正确口径重量的结果**（实词二字 containment，用户轮作参照分布）：
>
> | 指标 | 实测 |
> |---|---|
> | **零接续**（她的话里没有一个实词来自他刚说的那句） | **主动轮 91.7%（n=12） vs 用户轮 67.1%（n=246，参照）** |
> | **话题笔记本身与他刚说的零接续** | **100.0%（n=195）** |
>
> **根因在代码层**（不靠统计）：`runtime.py:_on_initiative` 无论"他刚说完"还是"长时间没人"，
> **一律**去 `InitiativeMemorySelector.select()` 拿记忆笔记当话题；`recent_summary` 只被用来**抑制"刚聊过"**的笔记，
> **从不被用来"优先接着聊"** ⇒ 笔记与当前对话**结构上无关**，措辞再改也接不上。
>
> **正确的形态是两种模式**（现在混成一种）：**刚聊过** → 接住当前线程；**长时间空闲** → 从记忆/未完成话题发起（本来就是对的）。
>
> **修法已落地**（`7ab111c`）：`continue_thread` 分流（默认 600s 内有互动即算"刚聊过"）——prompt 把"要提及的话题"
> 降级为"为什么会想说（只是由来，不是要你照念的句子）"，并加"先接住最近对话里悬着的一点""别重复你上一轮"；
> 空闲模式的 prompt **一字未改**（有反例守卫 `test_idle_mode_is_unchanged`）。
> **节奏那一刀保留**（`ef5c21c`，真实且可回退），但**降为次要**。
> **改完该看**：主动轮零接续向 **67%** 的参照靠拢、笔记零接续从 **100%** 下降。

**（以下是当时的基线记录，结论已被上面的更正取代）**

用户投诉原话：「主动模式似乎不会关联上下文，执行很机械」。当时我手上只有他贴的 2 轮，**所以先建靶子**。

**先证伪了我自己的第一判断**：我 dump trace 时把输入截到 150 字，看到 `You: 哈，我就`，差点报"她只被喂了半截对话"——
重打全文后证伪：**时间、用户的 app/UI 状态、最近 4 条完整对话全都进去了**（她也确实用上了：猫耳/白丝/工作台）。
又一个"探针撒谎"，这次是我自己的探针。

**基线（204 个主动轮）**：

| 指标 | 实测 |
|---|---|
| 相邻间隔 | 最短 119.6s / **中位 120.1s** / p90 120.4s |
| 最忙一小时 | **30 轮**（08-29 04 点）—— 正好 2 分钟一轮打满 |
| 复述话题笔记（字面 ≥6 字） | **2 轮（1.0%）** |
| 近重复自己（字面 ≥8 字） | **0 轮** |
| 自我回声（被喂的历史里含她上一次主动发言） | 2 轮 |

⇒ **主因是节奏**：`app/runtime/runtime.py:56 _initiative_cooldown = 120.0` 让她几乎**精确每 2 分钟**说一句
（中位 120.1s 就是 cooldown 下限）。**"念笔记"是低频（1%）**，不是通则——尽管我肉眼在最后两轮看到过（那两轮正是被贴出来的）。

**两个代理指标失效，不许当结论**：
- 「与最近对话的字面接续」中位 **0 字**、薄弱占 **99%** —— **自然接话本来就不必与上文共字**，
  这个指标无法区分"接住了"与"没接住" ⇒ **不能读作"99% 不关联上下文"**；
- 「近重复自己」0% —— 她的重复是**主题级**（两次都在催同一笔账）而非字面级，字面阈值抓不到。
⇒ 要测"关联/重复"必须**人判**，或做语义级（embedding）检测。这两条我记在这里，免得下次有人把它们当真。

**因此优化顺序被基线改写**（原计划先改 prompt 措辞）：

| 顺序 | 改哪里 | 性质 | 依据 |
|---|---|---|---|
| **1** | **节奏 ✅ 已落地**：`runtime.py:56` 120s 恒定 → **随空闲递进 120/240/480/960/1200s**（用户一活动即重置） | 纯逻辑，可测 | 中位 120.1s、峰值 30 轮/小时 |
| 2 | **陈旧/已兑现话题**：`initiative_memory.py` 的"被用过后用户接话了 → 冷却 6h→24h" | 纯逻辑 | 22:52 的笔记前提"等甜点到位"已被 22:43 的交付推翻，她仍在催 |
| 3 | **新鲜度口径 + 不依赖嵌入的兜底**：窗口从"最近 4 条"扩到"最近 N 分钟/20 条"；嵌入失败时用字面兜底而非放行 | 纯逻辑 | `initiative_memory.py:96` + `:64-70` fail-open |
| 4 | prompt 措辞："要提及的话题"降级为"话题提示（由来）"+ 加"先接住悬着的一点""别重复你上一轮" | **可见行为，要你的眼睛** | `prompts.py:53/64-68` |

**本步新增**（纯测量，不改她的行为）：判据 `initiative_note_echo`、`self_near_repeat`（补上 `verbatim_repeat` 只抓逐字的盲区）；
报告新增「主动轮体检」一节（`personality_report.py`）；语料扩到 **21 条**，并**把上下文冻进 fixture**
——否则跨轮判据的语料永远无法复现（`self_near_repeat` 的语料第一次生成时正是这样全红）。

**第 1 刀已落地**（`app/runtime/initiative.py::initiative_interval` + `runtime.py` 三处接线）：
`_initiative_escalation` 每说一次主动话 +1，用户一活动归零；有效冷却 = `min(120 × 2^step, 1200)`。
- **投影**（不是实测）：第一小时 **5 次**（旧：上限 30 次），之后每 20 分钟一次；
- **回退开关**：`INITIATIVE_MAX_COOLDOWN_SECONDS≤120` 即完全关闭递进（一条环境变量）；
- **负向验证**：把递进函数改成恒返回 base → **5 条测试红**，还原即绿；
- ⚠️ **要重启才生效**；生产效果（真实间隔中位数）只有等空闲时间过去才量得到。
- ⚠️ 我自己在这条测试里也犯过一次：第一版"每小时轮数"的循环把**落在小时之外**的那次也算进去了（报 6），已改为只数窗口内的（=5）。

### 10.12 主动轮 A/B：语义口径下的判决 —— **桥接有效，但"不给笔记"更差**（2026-09-12 深夜）

**方法**：从 trace 里冻结 **6 条真实的主动轮 payload**（含它们当时的"最近对话"块与他刚说的那句），
三臂只差一处，`TurnInput(text=payload, origin=INITIATIVE)` 走**生产入口**：
- `legacy` = payload **原样**（= 修复前生产实际发过的东西，最忠实的对照）；
- `bridge` = 已落地的那一版（笔记降级为"由来" + 两条搭桥规则）；
- `thread-only` = 桥接版**再删掉笔记整行**（我原本打算做的"更强修法"）。
臂的措辞**从代码里读出来**（`build_initiative_prompt(..., continue_thread=True)`），保证臂不会与出厂措辞漂移。

**指标教训（第二次栽在同一件事上）**：先用 containment（共享实词）量，结果她**明明引用了他的话**却得 0.00
——"说好了**「行」**就不许反悔哦"（他刚说"行"）、"都说了快**十二点**了"（他刚问"现在几点了"）。
**中文对话靠指代接话，实词复用率量不到关联性。** 换**语义口径**：仓库自己的 embedder
（`app.memory.embedder`，与 `initiative_memory` 同一套相似度体系）+ **用户轮作参照分布**。

| 臂 | n | 语义接续 中位 | p25 | p75 | <0.30 |
|---|---|---|---|---|---|
| legacy（生产原样） | 6 | **0.347** | 0.304 | 0.397 | **17%** |
| **bridge（已落地）** | 6 | **0.422** | 0.360 | 0.453 | **0%** |
| thread-only（不给笔记） | 6 | 0.397 | 0.336 | 0.424 | 0% |
| **参照 · 用户轮**（会回答他，构造上就该高） | 60 | **0.487** | 0.441 | 0.550 | 2% |

配对逐条：**bridge 胜 legacy 5/6**；bridge 胜 thread-only 4/6。

**结论**：① **已落地的 bridge 是真有效的**（0.347→0.422，低分率 17%→0%），但**未达正常回答的 0.487**；
② **"干脆不给笔记"反而更差**（0.397 < 0.422），且文本上退化成"你怎么还不睡"的复读
 ⇒ **我原计划的更强修法被自己的实验否掉了，不采用**；
③ 剩下的差距指向更深一层：**主动性的话题仍然来自记忆笔记，而不是当前线程**。
下一步该改的是**选话题**（让话题与他的消息相关、或让他没接住的那点优先），**不是继续改措辞**。

**局限（别过度外推）**：n=6/臂、单次运行；符号检验 p≈0.11（弱证据）；参照分布 n=60。
生产验证仍要等重启后 `--by-launch` 的主动轮窗口（目标：零接续向 67% 靠拢、语义接续向 0.487 靠拢）。

### 10.13 主动话题的最终设计：**刚聊过就别翻笔记**（2026-09-12/13 深夜，两轮实验定案）

**第一轮**（6 个真实时刻，参考句多为 1–3 字）：我做了"相关性选择"——只抬与线程相关的笔记（cosine ≥0.45），
不足则拒答。选择层看着很好：旧笔记相关性中位 **0.337**（6/6 全在"不相关"段），新选择要么拒答（5/6）
要么选到 **0.562**。**但那个 A/B 判不了**：6 条里 5 条的参考是"真的吗/hi/行"，而我已经实测过**这种长度下嵌入是噪声**
（"行" 对"用户喜欢憋尿" = 0.480）。

**第二轮**（只取"他刚说有实义"的 4 个时刻，参考 ≥10 字；语义接续＝回复与那句的余弦，正常回答参照 **0.487**）：

| 臂 | 中位 | 逐条 |
|---|---|---|
| legacy（生产原样，用不相关笔记） | 0.430 | 0.462, 0.415, 0.366, 0.445 |
| 相关性选择（我第一轮做的） | 0.419 | 0.440, 0.334, 0.399, **0.692** |
| **刚聊过时干脆不给笔记** | **0.480** | 0.419, **0.557**, 0.440, 0.520 |
| 参照 · 用户轮 | 0.487 | |

⇒ **最简单的方案最好**（0.480 ≈ 正常回答），**"相关性选择"被自己的实验否掉**。

**为什么它救不回来**：那条大胜（回复 0.692）和那条误配（0.334，问他鲸鱼栖息地却抬"口味偏好"）
**话题相关性都是 0.562** —— 在这个粒度上 embedder 分不开它们，**所以没有哪个门槛能调对**。

**最终设计**（`_initiative_may_raise_note`，一个决定、三处用途）：
- **他刚聊过且有实义**（≥6 字）→ **不抬任何笔记**，prompt 用"续话"形态（"先接住最近对话里悬着的一点"）；
- **长时间空闲** → 老行为（记忆笔记；"你还欠我一份甜点"本来就该说）；
- **他说的是"行/hi"这种无实义** → 仍可抬笔记（**按长度判，不按相似度判**——那个长度下相似度是噪声）；
- 顺带修掉的**真缺陷**：没有笔记时 prompt 曾拿到 `candidate["topic"]`（`intent.py` 的内部标识符
  `user_availability` / `relationship milestone 0.1`），被当成"要提及的话题"喂给她。现在**只有记忆笔记能成为话题**。
- 相关性选择那条路（`thread_texts`）**已整体移除**——不留"接了线但没有可观测差异"的死机构；
  有一条测试断言该参数不存在（`test_initiative_note_gate.py`）。

**局限**：n=4/臂、单次运行、跨臂窗口相差数十分钟；**"续话更好"是这一组数据上的结论**，不是普遍律。
生产验证要等重启后的主动轮窗口（`personality_report.py` 的主动轮体检 + 语义接续）。

| 2026-09-12 23:xx–09-13 00:xx（实现轮 8） | **主动轮**（用户投诉"不关联上下文、很机械"） | ① 主动轮体检（判据 `initiative_note_echo`/`self_near_repeat` + 报告新增一节）；② 节奏递进（120→1200s）；③ `continue_thread` 分流（笔记降级为"由来" + 两条搭桥规则）；④ 与记忆层的契约守卫；⑤ 话题选择：先做相关性选择、**被自己的实验否掉**，最终定为"刚聊过就别翻笔记"；⑥ 顺手修掉"内部标识符被当话题喂给她"的真缺陷 | 204 个真实主动轮的存档分析（只读）+ 6 组真 LLM A/B | 基线：间隔中位 **120.1s**、峰值 30 轮/小时、复述笔记仅 1%；语义接续（正常回答参照 0.487）：legacy 0.347–0.430 / 桥接 0.422 / 相关性选择 0.419 / **刚聊过不给笔记 0.480**；**pytest 1130 passed/30 skipped/0 failed** | **用户纠正我两次**（"节奏不是问题，是关联性"；以及我拿"能测的"当"要解决的"）；相关性选择这条代码已**整体移除**（不留死机构）；n=4/臂、跨窗口，结论仅限该组数据 | 删 `tests/test_initiative_{linkage,cadence,selection,note_gate}.py`、`tests/test_memory_contract.py`；`initiative_memory.py`/`runtime.py`/`prompts.py`/`personality_report.py`/`personality_checks.py` 用 git 还原 |

## 附：本文件的续表（§9 用）

| 日期 | 层 | 改动 | 冻结输入 | 判读 | 结论 | 回滚 |
|---|---|---|---|---|---|---|
| 2026-09-11 | — | 复核与勘误，未改动任何代码/配置/prompt | — | 证据分级见文首 | 修正了旧稿的模块数（30/16 → 实测值）、种子行号（:42 → :44）、pytest 可跑性、基线数字与 3 份过时文档标注 | `git checkout -- docs/personality-layer-handoff.md`（本文件当前 untracked） |
| 2026-09-11 深夜（实现轮 1） | 观测层 | ① 新增 `scripts/personality_report.py`；② `character_intent.py` 加 `CONTEXT_TAGS`/`SYSTEM_CONTEXT_TAGS`，`prompt_compiler.py:275` 改为由常量渲染；③ `response_interpreter.py` 加 `context_tags_unrecognized:<n>` 警告；④ 新增后端测试 9 例 + 前端覆盖锁 3 例（并入 `package.json`） | 500 轮真实 trace（只读） | **pytest 1002 passed/30 skipped/0 failed**（改前 993）、**前端 48 文件 0 失败**；prompt 渲染**逐字节一致**（有断言） | 观测层改动**不改变她的行为**（唯一新增是 trace 里的 warning，emitter 只读 `tts.failed:`）；这是后续任何人格改动的"改前基线" | 删 `scripts/personality_report.py`、`tests/test_personality_vocabulary.py`、`frontend/src/character/vocabulary-coverage.test.ts`；其余用 git 还原 |
| 2026-09-12 00:3x（实现轮 2） | 观测层 / 守卫 | ① `response_validator.py` 计 `emotion_coerced`/`behavior_coerced`（新增 `ValidatedResponse.warnings`，`decision_step.py` 汇入 `ctx.warnings`）；② `response_interpreter.py` 计 `attention_coerced`；③ 新增 `tests/test_logging_visibility.py` 防日志退化锁；④ 修 `personality_report.py` 的 `--json` 载荷（改名后残留旧 key，已抽成 `build_payload()` 并补测） | 同上 | **pytest 1010 passed/30 skipped/0 failed**、前端 48 文件 0 失败、`tsc --noEmit` exit 0；**三条守卫全部负向验证**（注入即红、还原即绿） | 负向验证当场抓出我自己的 vacuous-green 洞（`Array.filter(probe)` 返回 `[]` 也 truthy）；另更正 §7.1b：日志路由缺口**不存在**，别再立项 | 删两个新测试文件即可；`response_validator.py`/`response_interpreter.py`/`decision_step.py` 用 git 还原 |
| 2026-09-12 00:5x（实现轮 3） | **行为（一处）** | 修口是心非通道两层破坏：① `response_validator.py` 加 `_emotion_supported()` 接受复合 `surface>truth`；② `response_interpreter.py` 把 `parsed_intent.leak` 写回段落 + 修 `emotion_not_supported` 误报；③ 新增 `TestCompoundEmotionPath` 6 例（含**刻意设计**的特征测试）；④ 逐轮读 40 轮真实文本 + 257 轮客观指标（长度/开场/leak 漏失） | 257 轮真实 trace + 40 轮文本（只读） | **pytest 1017 passed/30 skipped/0 failed**；复合情绪从 `pout>happy`→`neutral` 变为 `emotion=pout, leak=happy`（前后对照已跑）；边界（半边非法/窄调色板）仍被拒并计数 | §10.4 后来用 raw spy 证明：模型**一直在发**复合情绪，修复前每发一次被吃掉一次 ⇒ 这处是**修正在生效的缺陷**，不是修潜在通道 | `git checkout -- app/runtime/response_validator.py app/runtime/response_interpreter.py` + 删 `TestCompoundEmotionPath` |
| 2026-09-12 01:xx（实现轮 4） | **行为（一处）+ 测试** | ① 落地 §10.3 的 A/B 结论：`prompt_compiler.py` 第 10 条示例的 `energy` 改为 5 个不同取值（intensity/attention 一字未动）；② 新增 `TestExampleValuesAreTheRealAnchor` 2 例（防压平 + attention 特征）；③ 把 4 个孤儿测试接进 `package.json` | 10 条真实用户消息冻结两臂（`.tmp/ab-frozen-inputs.json`）+ 20 次真实 LLM 调用 | 机器可判：energy 恰为 0.5 从 **62%→29%**、不同取值 3→6、mean 0.49→0.51；对照 intensity 62%→65%、attention 17/17 全 user；**pytest 1019 passed/30 skipped/0 failed**、前端 **52 文件 0 失败** | 试点 n=10×2，文本好坏**未由人判**；这是"改声音"，重启后需你自己听/读再定去留 | `git checkout -- app/runtime/prompt_compiler.py frontend/package.json` + 删该测试类 |
| 2026-09-12 12:xx（实现轮 5） | 观测层 / 判读工具 / 收尾 | ① **生产级离线 harness** `.tmp/ab-offline.py`（真 LLM + 全流程 + 独立沙箱 + raw spy）并跑出 §10.4 的结论；② `docs/personality-rubric.md`（可填 rubric）+ `scripts/personality_blind.py`（匿名盲测表 + key）+ 8 例测试；③ `.tmp/audit_pytest_plugin.py` **提升为 `scripts/sandbox_pytest_plugin.py`**（原文件埋在 gitignore 里、全仓无引用）；④ `PERFORMANCE_AUDIT.md` 加过时横幅 | 10 条真实用户消息冻结；两臂各 8 轮真 LLM 调用（共 24 次，含 legacy 臂） | 机器可判：模型原始 energy 钉死率 flat **86%** vs landed **21%**；复合情绪在两臂都出现（4/14、5/14），**修复前 validator 会 1:1:1 吃掉**（raw 1 段 → post 0 段 → `emotion_coerced:1`）；**pytest 1032 passed/30 skipped/0 failed**（含并行工作线新增的 5 个）、前端 52 文件 0 失败 | 离线 harness **代码路径生产级、上下文不是**（leak 率 38% vs 生产 2.6% ⇒ 绝对率不可外推）；盲测表**尚未有人判读** | 删 `.tmp/ab-offline*.py`、`scripts/personality_blind.py`、`docs/personality-rubric.md`、`tests/test_personality_blind.py`；`PERFORMANCE_AUDIT.md` 用 git 还原 |
| 2026-09-12 13:xx（实现轮 6） | 观测层 / 词表 / 决定 | ① `attention` 语义读清并锁成测试（**决定不动**，理由见 §10.7）；② 新增 `config/emotion_vocabulary.json` 作情绪集合的单一真值 + 前后端双向锁 + 双向负向验证；③ 新增 `frontend/src/ui/telemetry-sink.ts`（两条 0 订阅方流的消费者）+ 在 `main.tsx` 安装 + 挂 `window.__personalityTelemetry` | 无 LLM 调用（纯代码/测试） | **pytest 1033 passed/30 skipped/0 failed**；前端 **55 文件 0 失败**；`tsc --noEmit` exit 0；删 `love` 的负向验证两边都红、还原即绿 | VAD 数值分歧**故意未统一**（63/69 格不同，统一=发明真值）→ 进 §10.1；**前端两处改动需 `npm run build` 才生效，本轮未部署** | 删 `config/emotion_vocabulary.json`、`frontend/src/ui/telemetry-sink*.ts`、`attention-semantics.test.ts`、`emotion-vocabulary-sync.test.ts`；`main.tsx`/`package.json` 用 git 还原 |
| 2026-09-12 16:xx（实现轮 7） | 判据库 / 规则遵守率 / fixture / **诊断** | ① 提升离线 harness 为 `scripts/personality_ab.py`（并改成**可注册变换臂**，一个臂一个变量）；② `scripts/personality_checks.py` 10 条机械判据 + 报告接入（缺陷分类 + 规则遵守率 + 按重启自动切分改前改后）；③ 冻结 fixture 语料 17 条 + runner；④ VAD 优先级锁；⑤ `tests/test_personality_ab_arms.py` 把"一次只动一样"变成**机器强制**；⑥ §10.8 的 intensity 诊断（5 臂） | 500 轮真实 trace（只读）+ 5 臂 × 6 输入真 LLM 调用 | **pytest 1080 passed/30 skipped/0 failed**、前端 56 文件 0 失败；缺陷计数：default_dials 44、inert_context_tags 50、emotion_text_contradiction 37（**该数后被证为虚高 42%，见 §10.10**）、over_length 13…，rule 6 违反 26.4%；intensity 诊断：档位边界是磁铁（83%→33%），示例是承重的（压平后 100%/单值），模板无效果 | **纠正了我自己一个错推断**（"示例不是 intensity 的锚"是错的）；候选修法**指标达标但行为没变丰富**（范围仍 0.35–0.55）⇒ **未落地**，进 §10.1 待你定；一个未受控观察（energy 也变 0%）未复测 | 删 `scripts/personality_{checks,ab,ab_compare,fixture_*}.py`、`tests/fixtures/personality/`、三个新测试文件；`personality_report.py`/`package.json` 用 git 还原 |
