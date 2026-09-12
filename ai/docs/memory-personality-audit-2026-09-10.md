# 记忆人格层审计报告 — 2026-09-10

审计人：主 Agent（妈妈）｜范围：`app/memory/**`、两个本地小模型的接线、编译/提示注入的最后一公里
快照时刻：2026-09-10 21:43–22:00（工作树当时正在被并行修改，见 §7 时效声明）

**方法**：逐行读码 + 复跑仓库自带度量脚本 + 在**活库的只读备份快照**上跑三方对照消融 + 全量日志取证。
**未改动任何源码**；新增文件仅 `.tmp/audit-eval/*`（快照与探针）与本报告。

---

## 0. 一句话结论

**升级有用，但不是均匀地有用。**

- **真正的收益**在"离线小脑 + 时间语义 + 反思层"：有落库产物、有回归集背书、fail-open 设计干净。
- **两个小模型的实际战果差距极大**：嵌入模型（Qwen3-Embedding-0.6B）在项目自己的回归集上只换来 **+1/17**，且唯一翻盘靠 **0.002** 的余弦余量；重排模型（Qwen3-Reranker-0.6B）在**检索路径上默认休眠且实测零增益**，在**情绪路径上两周零触发**，只在残留染色上真跑——而那份分数**没有门槛约束**。
- **两个必须马上处理的问题**（都不是升级本身带来的，但它们正把升级的成果吃掉）：
  1. 抽取管线现场崩溃（今日 2 次），崩溃点之后的开环续接与仲裁**从未被观测到执行过**；
  2. 编译记忆四段文件**全部消失**，"重要事实/长期情况"每轮往 prompt 里注入的是「（暂无）」占位符。

---

## 1. 硬件与依赖事实（先判死/活的前提）

| 项 | 事实 | 证据 |
|---|---|---|
| 嵌入模型 | `qwen3-emb-0.6b-int8.onnx` 585.1 MB + `tokenizer_qwen3.json` 10.9 MB，就位 | `models/embedding/` 实测 |
| 回滚模型 | `bge-small-zh-v1.5-int8.onnx` 22.9 MB 仍在原地 | 同上 |
| 重排模型 | `qwen3-reranker-0.6b/model.safetensors` 1136.4 MB，就位 | `models/reranker/qwen3-reranker-0.6b/` |
| 运行时 | onnxruntime 1.26.0 / tokenizers / torch 2.7.1+cu128 / transformers 4.57.6，CUDA 可用 | `D:\conda\python.exe` 实测 import |
| 活配置 | `config/.env` **没有任何** `MEMORY_*` / `RERANKER_*` 键 → 全部走代码默认值 | `config/.env` 全量 grep |
| 原型语料 | 情绪 9 标签 100 句；残留 5 标签 20 句；向量缓存均在 `data/memory/` 且与语料哈希同步 | `config/*.json` + `data/memory/*.vectors.json` |

推论：`MEMORY_EMBEDDINGS=1`、`RERANKER_ENABLED=1`、`RERANKER_PREWARM=1`、`RERANKER_DEVICE=cuda`、
**`RERANKER_RETRIEVAL=0`（休眠）**、`RERANKER_TOPK=0`（全量重排）、`MEMORY_COSINE_FLOOR=0.40/SPAN=0.60`。

---

## 2. 小模型 A：Qwen3-Embedding-0.6B（嵌入）

### 2.1 它是活的，而且覆盖是完整的

- 活库 `active=1` 的 **75 条记忆 100% 有向量**（1024 维，4096 B blob，`typeof=blob` 单一长度）。
  未嵌入的 147 条**全部是 `active=0`**（被取代/过期/软删）——所以"覆盖率 40%"是错觉，**工作集是满覆盖**。
- 写入点 `MemoryStore._compute_embedding`（`app/memory/store.py:552-569`）在每次 `upsert_memory` 时执行；
  查询向量在每个 ranking 里只算一次（`store.py:839-849`）。
- 缺失补嵌 `backfill_embeddings`（`store.py:942-1020`）：指纹变更即全量重嵌（`store.py:972-974`），
  否则只补 `embedding IS NULL`（`store.py:978`），每次 50 条，挂在离线档期（`ticker.py:275-280`）。

### 2.2 但它在"项目自己的度量"上只换来 +1/17

我在活库备份快照（`.tmp/audit-eval/memory.db`）上跑 `scripts/run_memory_eval.py` 三方对照：

| 配置 | 总分（非已知缺口） | 已知缺口 | 失败用例 |
|---|---|---|---|
| A 生产默认（向量开） | **17/17** | 1/3 | — |
| B 嵌入通道关 | **16/17** | 0/3 | `praise-episode` |
| C 向量开 + 检索重排开 | **17/17** | 1/3 | — |

**A 与 B 的差 = 1 个用例。** 我进一步用探针（`.tmp/audit-eval/probe.py`）定位到机制：

```
id=  70 score=0.2726 vec=0.2533 reasons=['vector_match', 'recent', 'frequently_used']
        :: 用户对AI'你真可爱'...  （query: 我有没有夸过你）
```

合格线是 renormalized ≥ 0.25（`store.py:169`），等价的原始余弦门槛 = 0.40 + 0.25×0.60 = **0.55**，
而这条记忆的原始余弦是 **0.552**。**余量 0.002。** 关掉向量后它没有任何证据（无词汇重叠、无 tag），
被证据闸门拦下（`store.py:878-886`）→ 用例失败。

> 结论：585 MB 的模型在当前回归集上的全部可测价值，押在一个 0.002 的余量上。

### 2.3 它承诺要修的"弃权缺口"一个都没修好

`tests/fixtures/memory_eval.json` 的 `known_limitation` 注释白纸黑字写着
**"Durable fix: stronger embedding model or query-intent classification"**。
结果（配置 A）：`occupation` 仍是 `GAP!`，`abstain-fruit` 仍是 `GAP!`（只有 `abstain-pet` 过了）。
即：**换更强的嵌入模型并没有兑现这条注释给出的承诺。**

### 2.4 阈值校准对新引擎已经退化（我现场复测）

重跑 `scripts/calibrate_embedding_thresholds.py`（75 docs，只读）：

```
related query→doc 最小（排除 occupation） = 0.522
unrelated query→doc  p95=0.485  p99=0.538  max=0.548
→ 脚本自己给出的建议：COSINE_FLOOR=0.535，VECTOR_EVIDENCE(renorm) ≈ -0.011
```

两个分布**重叠**（related 最小值低于 unrelated p99），脚本求出的门槛是**负值**——即"没有可用的正证据阈值"。
而现行硬编码 `0.40/0.60`（`store.py:141-142`）给出的 0.55 只比 unrelated 观测最大值（0.548）高 **0.002**。

`store.py:127-146` 的注释写的是"floor 0.40 / span 0.60（无关 p99=0.557，相关 ≥0.52）"——
数字大致对得上（我这次是 0.538/0.522），但**注释没有说出最关键的那句：这两堆分不开**。

### 2.5 嵌入模型的真正杠杆可能在别处（但无度量）

它同时是所有"小脑闸门"的探针，全部 fail-open：

| 闸门 | 位置 | 有无量化效果度量 |
|---|---|---|
| 低信息回合检测（刷屏跳过抽取） | `extractor.py:100-126` | 无 |
| 摘要语义未变 → 跳过抽取+仲裁 | `extractor.py:129-146` | 无 |
| 开环语义续接（原地更新保 ID） | `extractor.py:149-209` | 无（且见 §4.1，从未观测到触发） |
| 合并聚类 | `merger.py:68-104` | 无 |
| 仲裁候选配对 | `arbitrator.py:76-119` | 无 |
| 洞察近重去重 | `reflection.py:228-259` | 无 |
| 主动话题抑制 | `runtime/initiative_memory.py:61-97` | 无 |

---

## 3. 小模型 B：Qwen3-Reranker-0.6B（重排）

### 3.1 它确实在跑

实机日志 34 次 `Reranker loaded (quantized=False, device=cuda) in 4.4–11.6s`。
预热走一条"等语音栈就绪再加载"的门（`bridge/server.py:478-516`）。

### 3.2 四条接线，战果差别是"零 / 零触发 / 真跑但没门规 / 不可分离"

**(1) 检索精排 —— 默认休眠，且我实测确认为零增益**

`store.py:891-906`：`RERANKER_RETRIEVAL` 默认 `"0"`，全仓库没有任何地方设成 1。
注释自己承认："measured 2026-09-06 … 13/14 with and without — no measurable gain"。
**我独立复现了这一点**：配置 C（开着）与配置 A（关着）**完全一致，17/17**。

**(2) 情绪原型 —— 两周日志里零触发**

全量日志（`logs/*.log` + `logs/launches/*/services/*.log`，2026-08-27 → 09-10，319 个文件）：

```
prototype vote    0        ← 情绪原型投票（含 abstain 分支）一次都没打
residue rank     38        ← 同一窗口，残留染色在跑
```

原因在调用条件：`emotion_step.py:128-152` 先 `if ctx.segments: return`、再 `if ctx.emotion != "neutral": return`、
再用关键词扫一遍，三条都不满足才轮到原型；而 `prototype vote` 的 logger 是 `memory.prototypes`
（`prototypes.py:22`），自 09-06 日志路由修复（`bridge/server.py:308-315`）后**必然可见**。

而这条零触发的路径恰好是最贵的那条：`RERANKER_TOPK=0` 意味着**重排全部 100 句**，
按实验实测 139 对/秒（`logs/reranker_experiment.log:7`）推算 ≈ **0.72 s/次**。

**(3) 残留染色 —— 真跑，但同一份分数用了两套门规**

`residue rank` 38 次落地，实机分数是 **0.042 / 0.045 / 0.064**。
`classify()` 的校准门槛是 `RERANKER_MIN_SCORE=0.15`（`prototypes.py:41`）——
按那个门规这三次全是"弃权"。但残留走的是 `rank()`，**`rank()` 完全不过门槛**（`prototypes.py:290-298`），
argmax 直接出标签。`classify()` 过门、`rank()` 不过门，两个消费者对同一份 P(yes) 用了不一致的纪律。

附带风险：前端给这个请求的预算只有 **500 ms**（`frontend/src/character/performance/ResidueIdleTint.ts:20-21`），
超时即静默保留旧染色。20 对 + 800 字上下文 + 一次向量编码能否稳进 500 ms，没有测量记录。

**(4) 仲裁 / 反思的候选排序 —— 逻辑合理，但贡献不可分离**

`arbitrator.py:126-155`（把候选按真实相关度重排，避免高重要度但无关的旧记忆挤掉真冲突）、
`reflection.py:261-285`（把余弦判定的"疑似重复"交给成对裁判确认）都写得干净、fail-open。
但没有任何 A/B 证据说明它们比纯余弦更好。

### 3.3 实验证据被单边引用（诚实性问题）

`logs/reranker_experiment.log` 第 31-33 行同时有两行结论：

```
cosine:   corpus LOO 12/20, correct-margin median 0.0476
reranker: corpus LOO 16/20, correct-margin median 0.3308     ← 改善
  real:   cosine 12/20  →  reranker 10/20                    ← 变差
```

而 `reranker.py:6-8` 的模块 docstring **只写了前者**（"corpus leave-one-out 12/20 → 16/20"），
真实样本上从 12/20 掉到 10/20 这半张表没被引用。按项目纪律（"报告不得夸大证据"）这条要修。

### 3.4 文档与代码漂移

| 位置 | 写的 | 实际 |
|---|---|---|
| `reranker.py:1` | "CPU, torch dynamic int8" | 默认 CUDA bf16、不量化（`reranker.py:222-239`；实机日志 `quantized=False, device=cuda`） |
| `reranker.py:15` | "~0.7GB resident, zero VRAM" | 实测 GPU 峰值 2734 MiB（`reranker_experiment.log:8`），常驻权重 1.1 GB+ |
| `reranker.py:232-235` | int8 会毁掉 yes/no 校准 → 改为 opt-in | 与 :1/:15 自相矛盾（前者才是现状） |

int8 路径（`RERANKER_QUANTIZE=1`）现在是死路，且注释自己证明它会把 angry 0.84 → pout 0.60。

### 3.5 代价账

- 显存：评分峰值 2734 MiB，评分后 `empty_cache()` 归还保留块（`reranker.py:324-331`，为修 4.0 GB 常驻而加）
- 加载：4.4–11.6 s（已预热）
- 每轮成本：情绪路径（若触达）≈ 0.72 s；残留路径 20 对 ≈ 0.14 s（+ 编码）
- 当前显卡只有 8 GB，审计时已占用 6207 MiB

---

## 4. 逐模块死活判定

| 模块 | 判定 | 证据 |
|---|---|---|
| 时间语义（`state`/`observed_at`/`expires_at`/decay） | **活** | schema v5/v6 于 2026-09-04 应用；`decay_memories`+`expire_memories` 在离线档期（`ticker.py:271-274`、`331-332`） |
| 反思层（insight / relationship_style） | **活且有效** | 6 条 insight + 6 条 relationship_style（09-04~09-07）；`compiler.py:349-355` 把它编进"重要事实"；`sqlite_memory.py:288-302` 每轮携带 relationship_style |
| 小脑①低信息检测 | 活（无效果度量） | `extractor.py:100-126` |
| 小脑②摘要未变跳过 | 活（无效果度量） | `extractor.py:129-146`、`455-457` |
| 小脑③情绪二次意见 | **零触发** | 日志 0 次（§3.2-2） |
| 小脑④开环语义续接 | **从未观测到触发** | `sync_open_loops` 的原地更新日志出现 0 次；且它位于崩溃点之后（`extractor.py:478`），见 §4.1 |
| 冲突仲裁 | **从未观测到触发** | `Arbitration retired` 出现 0 次；同样位于崩溃点之后（`extractor.py:486`） |
| `retrieval_audit` 表 | **死表** | 最后一次写入 2026-07-29；写入点已在 `4556910`(2026-08-11) 移除，现仅存建表/删表引用（`store.py:411`、`1071`、`1202`） |
| 检索精排 | **休眠**（有意识地被留成备而不用） | `store.py:896` + 我的配置 C 实测 |
| 编译记忆（facts/longterm/today/week） | **全线空转** | 见 §4.2 |

### 4.1 现场崩溃：抽取管线（今日 2 次）

```
logs/launches/0c1c2ce3-.../services/bridge.log
20:11:21.000 ERROR Background memory task failed: _on_turn_threshold
20:24:15.811 ERROR Background memory task failed: _on_session_end
  ...
  File "app/memory/extractor.py", line 470, in run_extraction_pipeline
      facts, stored_rows = extract_facts(
  ValueError: not enough values to unpack (expected 2, got 0)
```

机制：抽取 LLM 返回空时，`extract_facts` 返回裸 `[]`（`extractor.py:332`），
调用方却按 2 元组解包（修复后行号 `extractor.py:473`）→ 整条抽取循环在此中断。

**这个 bug 的修复已经在工作树里了**（`extractor.py:333-339`，落盘 21:52:30，未提交）；
但**正在运行的 bridge 起于 20:10:32，加载的是旧代码**（`__pycache__/extractor*.pyc` 停留在 09-05），
所以它今天已经崩过两次，**要重启才会生效**。

崩溃位置的连带影响（`ticker.py:282` 之后的全部跳过）：
滚动摘要持久化、`compile_today_and_assemble`、以及 **`sync_open_loops` 和仲裁**
（都在 `extractor.py:473` 之后）——这正好解释了为什么这两者的日志出现次数是 0。

> 即：**"开环语义续接"和"冲突仲裁"这两个新模块的 0 触发，主因很可能不是设计问题，而是被上游崩溃饿死的。**
> 因此 08-24 的开环日新建 29 条 → 09-09/09-10 的 3/2 条这个"churn 下降"，**不能归功于小脑④**；
> 目前它是无解释的相关性。（`_migrate_v5_cleanup` 会过期 "（无）" 开环，是另一个候选解释。）

> ⚠️ **修正（2026-09-10 23:30，见 §8.6）**：上面这条"0 触发"**是时间有界的观测，现已部分被推翻**。
> 全量日志复查：`Open loop #... updated in place (semantic continuity)` **共 3 次**
> —— 22:37:53（#205）、23:29:48（#205、#232，重启后）。我最初统计时这些行还没产生
> （我 grep 于 22:0x 之前，而首条在 22:37:53）。
> 因此正确表述是：**小脑④确实会跑；崩溃只解释了"部分循环被吞掉"，不是永久饥饿。**
> `Arbitration retired` 至今仍为 0（仲裁要走到真正退休才落日志，属正常静默）。
> `prototype vote` 自 09-06 路由修复以来**仍为 0**，那条结论不变。

### 4.2 编译记忆全线空转（这是当前对"人格感"伤害最大的一条）

**实测**：`data/memory/compiled/<角色>/` 下
`facts.md / longterm.md / today.md / week.md` 及对应 `.fp` **一个都不存在**；
三个角色的 `memory.md` 四段**全是「（暂无）」**（jingyu 的那份今天 21:48:30 刚被重写，依旧是空）。

**对照**：
- `data/backups/recovery/20260813T1436Z/compiled/alice/facts.md` 356 B、`monika/facts.md` 247 B —— 有真内容
- 上一轮会话留下的 `.pytest-tmp/realdata-copy/` 里，`alice/monika/jingyu` 的
  `facts.md`、`longterm.md`、`week.md`、`today.md` 全部存在（mtime 2026-08-28）—— 有真内容

**注入路径**：`sqlite_memory.py:310-317` 调 `get_prompt_compiled_memory`（`compiler.py:150-168`），
它只读 `facts` + `longterm` 两段；两段文件缺失 → 回落到 `get_compiled_memory` = `memory.md`
→ **每轮 prompt 的"重要事实/长期情况"注入的是占位符文本**。
`compiler.py:356-358`（无事实才清段）和 `244-260`（无今日回合才清 today）都不会删掉"有 7~15 条活跃事实"的段文件。

**候选根因（假说，未证实）**：`_call_llm` 的空响应处理存在**模块间不对称**：
| 模块 | max_tokens | 空响应重试 |
|---|---|---|
| `reflection.py:95-105` | 2000 | **有**（`for _ in range(2)`） |
| `arbitrator.py:59-69` | 1600 | **有** |
| `extractor.py:262` | 1024 | **无** |
| `compiler.py:212` | 1024 | **无** |
| `merger.py:43` | 512 | **无** |

reflection 与 arbitrator 都留下了"thinking 模型会烧完 token 返回空 → 加大预算 + 重试一次"的修复注释，
而 compiler/extractor/merger 没有。今天两次空响应（→ 崩溃）正好落在**没修的那一类**里。
这条假说与 §4.1 症状自洽，但**我没有直接证据**证明 compiler 的 `_call_llm` 就是返回空的那个环节。

**判别性检验（最低成本）**：给 `compiler._call_llm` 加一行空响应日志（或在修复 §4.1 后重跑一次
`compile_and_assemble`），看 `facts.md` 是否回来。

> ⚠️ **结论更新（同日 23:45，见 §8.1 与 §8.7）**：判别性检验已完成，本节有**两个独立成因，且都已修复**：
> 1. **token 预算低于推理下限**（假说**已证实**，真机实测：1024 → 4/4 空；2048 → 正常）——详见 §8.1；
> 2. **纯度高得多的那一个**：`tests/conftest.py` 只重定向了数据库、没重定向编译记忆目录树，
>    于是**每跑一次测试就把活数据的 `facts.md`/`today.md` 删掉、并用空段重写 `memory.md`**。
>    哨兵实验坐实，详见 §8.7。这一条才是"段文件从 08-28 起长期消失"的主因。

---

## 5. 覆盖与测试

- 记忆相关 pytest：**97 passed**（`--basetemp=.tmp/pytest-audit -p no:cacheprovider`；
  默认 `pytest.ini` 的 `cache_dir` 在受限环境会触发 PermissionError，是环境问题不是代码问题）
- `tests/conftest.py:30` 默认 `RERANKER_ENABLED=0` —— **测试不带模型跑**，纪律正确；
  但这意味着重排的**真实质量**只在 `scripts/experiment_*` 与 `calibrate_*` 里被度量。
- 度量产物的**可复现性缺口**：`prototypes.py:31` 引用的"73 % decided-accuracy @ 65 % coverage"
  在仓库里**没有留存输出**（`logs/` 下只有 `reranker_experiment.log`，那是另一个脚本）。
  本次我**刻意没有复跑** `calibrate_reranker_gates.py`（会再占 1.1 GB 显存，而显卡已用 6207/8151 MiB）。
- 顺手发现的小死码：`prototypes.py:63-64` 的 `_corpus_hash()` 从未被调用
  （`_ensure_vectors` 自己算 hash，`prototypes.py:111`）。

---

## 6. 建议动作（按性价比排序，含改动面）

### 立刻（零或极小改动）
- **A.** 重启 bridge，让 `extractor.py` 的修复生效，然后确认 `_run_extraction_cycle` 不再报
  `not enough values to unpack`。**改动面：0 文件**（重启即可）。
- **B.** 把 `compiler._call_llm`（`compiler.py:202-214`）对齐 reflection 的写法：
  `max_tokens` 提到 2000 + 空响应重试一次。
  **改动面**：`app/memory/compiler.py:202-214`；连带调用方 `facts_digest`/`today_digest`/`week_digest`/`longterm_digest`（同文件）；
  连带测试 `tests/test_memory_daily_catchup.py`（monkeypatch 了 `_llm_adapter_global`，应不受影响）。
  修完**手跑一次** `compile_and_assemble` 看 `facts.md` 是否回来 —— 这是判定 §4.2 根因的关键一步。
- **C.** 决定 `RERANKER_RETRIEVAL` 的去留：实测零增益 → 要么删掉 `store.py:891-906` 那段死代码，
  要么在文档里写清"备而不用，实测无增益"。
  **改动面**：`app/memory/store.py:891-906`（纯删/纯注释，无调用方）。

### 短期
- **D.** 修 `reranker.py` 头部 docstring（`reranker.py:1`、`:15`、与 `:232-235` 自相矛盾处），
  并把 `logs/reranker_experiment.log:31-33` 的"real 12/20 → 10/20"补进 `reranker.py:6-8`。
- **E.** 重跑 `calibrate_embedding_thresholds.py`，把"两分布重叠、无可用正阈值"的结论写进
  `store.py:127-146` 的注释，别让注释暗示 0.40 能把两堆分开。
- **F.** 残留染色：给 `rank()` 补上与 `classify()` 一致的门槛（或明确注释"residue 有意不过门"），
  并核对前端 500 ms 预算 vs 实测延迟（`ResidueIdleTint.ts:20-21` vs `management.py:774-829`）。
  **改动面**：`app/memory/prototypes.py:260-299`、`app/runtime/management.py:774-829`；
  连带测试 `tests/test_prototype_rerank.py`、`tests/test_classify_residue_fallback.py`。
- **G.** 复活或拆除 `retrieval_audit`（现在是死表 + 死写入点）。**涉及删除，先扫全仓引用**。

### 中期
- **H.** 情绪原型语料（100 句）现在处在"零触发 + 最贵"象限：要么把它接进真实回退路径并做一次
  A/B（关键词兜底 vs 原型票），要么承认它是研究性资产、把 `RERANKER_TOPK` 设成 2 以绑定延迟。
- **I.** 给"小脑"各闸门补一条最小度量（例如离线重放最近 N 组摘要/开环，统计闸门命中率与误伤率），
  否则升级的效果永远只能靠单点实验说话。

---

## 7. 诚实边界（未验证 / 无法验证）

1. 我跑评测用的是活库的**只读备份快照** `.tmp/audit-eval/memory.db`（`sqlite3.backup`），
   活库本身只做了只读查询（`mode=ro`）。评测脚本本身是只读设计（`run_memory_eval.py:1-8`）。
2. **工作树正在被并行修改**：`app/memory/extractor.py` 落盘于 21:52:30，
   `app/runtime/*` 与 `app/models/http_adapters.py`、`app/providers/llm/openai_adapter.py` 等
   在 20:45–21:26 之间变动（含新增的 `stream_json.py`/`turn_stream.py`/`stream_reply.py`）。
   所以本报告的"当前状态"有**分钟级时效**，且 §4.2 的根因假说可能已被那次重构改动影响。
3. §4.2 的根因**是假说**，不是结论。已验证的是症状（段文件缺失 + prompt 注入占位符）与
   代码不对称（§4.2 表格）；未验证的是 compiler 的 `_call_llm` 究竟返回了什么。
4. `73 % / 65 %` 这条校准结论**未复跑**（显存冲突），仓库内也无留存产物 → 我只能标注"无法验证"。
5. `prototype vote` / `residue rank` 的计数只覆盖磁盘上留存的日志；
   09-06 之前的日志会因路由缺失而看不到 `memory.*` 的 INFO，所以"零触发"严格来说
   是**自 09-06 路由修复以来**的零触发（该窗口内 residue 有 38 次对照）。
6. 我没有验证"小脑"各闸门对最终对话质量的影响 —— 项目里**不存在**这样的端到端度量。

---

# 8. 修复记录（2026-09-10 晚间，同一会话内落地）

§4.2 的根因假说**已被真机实验证实**，不再是假说。

## 8.1 根因（真机实测，非推断）

用生产同一条路径（`resolve_active_llm_config()` → `OpenAILLMAdapter`）打真实 provider
（`deepseek-flash` @ tokenrhythm），喂真实记忆数据：

| 调用 | max_tokens | 结果 |
|---|---|---|
| `system_compile_facts` | 1024 | **chars=0，4/4 全空**，`finish_reason=length`，`completion_tokens` 1023/1024 |
| 同上 + `reasoning_effort=low` | 1024 | 同样 chars=0 → **effort 不是杠杆** |
| `system_compile_facts` | 2000 | chars=222 / 211，`finish=stop` ✔ |
| `system_fact_extraction` | 1024 | 1/2 正常；1/2 被**截断成非法 JSON**（静默 0 事实） |
| `system_fact_extraction` | 2000 | `finish=stop`，937 chars ✔ |
| merger 合并裁决 | 512 / 1024 / 2048 | 1/2 空 / 1/2 空 / **2/2 正常** ✔ |

结论：**这是推理模型，先烧 1000–1700 completion token 推理，再写正文。**
低于该下限时正文一个字都出不来（`finish_reason="length"` + 空 content）。
`reflection.py`(2000) 与 `arbitrator.py`(1600) 早已为此修过并留下注释，
**`compiler.py`(1024) / `extractor.py`(1024) / `merger.py`(512) 从未被修** —— 这就是编译记忆空转的根因。

放大机制：`generate_text` 把**所有异常静默变成 `""`**，而所有记忆调用方把 `""`
读作"无事可做"（fail-open），所以整条链停了几天，**日志里一行都没有**。

## 8.2 改动面（8 个源文件 + 2 个测试文件）

| 文件 | 改动 |
|---|---|
| `app/models/http_adapters.py` | `generate()` 新增并透传 `timeout`（原来 `generate_text` 收下就丢）；`generate_text()` 现在①尊重 timeout ②空回复且 `finish_reason=="length"` 时**自动加倍预算重试一次**（下限 2048 / 上限 4096）③异常与仍然空回复改为 **WARNING 记录**而非静默 `""`；新增模块 logger |
| `app/memory/compiler.py:202-220` | `_call_llm` max_tokens 1024 → **2048**（附实测依据） |
| `app/memory/extractor.py:253-269` | `_call_llm` 1024 → **2048** |
| `app/memory/extractor.py:351-378` | `extract_facts` 在回复不可解析/非数组时**打 WARNING**（原来静默丢整窗事实） |
| `app/memory/merger.py:36-47` | `_call_llm` 512 → **2048** |
| `app/memory/reranker.py:1-35` | docstring 纠正：CUDA bf16 默认（非 CPU int8）、常驻 ~1.1GB / 峰值 2.7GB（非 0.7GB/零显存）；并把实验的**两半**都写进去（含 real 12/20→10/20 退化） |
| `app/memory/store.py:127-155` | `_renormalized_cosine` docstring 记录实测波段**重叠**（related min 0.522 < unrelated max 0.548）及 0.25 证据线只是尾切、不是判别边界 |
| `app/memory/store.py:891-905` | 检索精排的休眠注释补上第二次独立复现（17/17 开=关）与成本 |
| `app/memory/prototypes.py` | 删除从未被调用的死码 `_corpus_hash()` |
| `scripts/calibrate_embedding_thresholds.py` | 先打**可分性判决**：波段重叠时明确说"没有可用阈值"，并给退化的（≤0）建议门槛打 `DEGENERATE` 标记 |
| `tests/test_memory_llm_budget.py`（新，13 例） | 截断重试/预算下限/超时透传/静默失败必须告警/三模块预算 ≥2048/`([], [])` 契约 |
| `tests/test_memory_render.py` | 修过期断言（`_observed_label` 已含 HH:MM），并新增"label 必须带时钟"的回归用例；期望值改为**从同一条 iso 推导**，消除跨分钟抖动 |

## 8.3 验证

- **单元**：新 13 例全过；全量 `1 failed / 952 passed / 30 skipped`（基线 `3 failed / 936 passed`）。
  唯一残留失败是 §8.5 的越界项。
- **真机重试**：故意用已知必空的 `max_tokens=1024` 调 `generate_text` → adapter 自动重试，
  **恢复 250 字，19.1s**（约 8s 失败 + 11s 成功）。
- **活数据恢复（不需要重启）**：`get_prompt_compiled_memory` 每轮从磁盘读段文件，
  所以用修好的代码在外部跑 `compile_and_assemble` 即立刻生效：

  | | 文件数 | prompt 注入 | 还是占位符？ |
  |---|---|---|---|
  | 修复前 | 13 | — | 是（全「（暂无）」） |
  | 修复后 | **33**（+20 / −0） | jingyu **540 字**、alice 401 字、monika 786 字 | **否** |

  备份留在 `data/memory/compiled_backup_20260910T232056/`。数据库**只读**（`facts_digest` 仅 list）。

## 8.4 尚未落地 / 需要你定夺

1. **应用未重启**：跑着的 bridge 仍是旧代码，所以**活进程里的抽取管线还在崩**
   （`extract_facts` 空回复 → `ValueError`）。重启即可加载修复，但重启会**一并加载工作树里
   那 64 个未提交文件**（别人在做的流式重构）→ 我没有擅自重启。
2. **`config/services.json` 的 `asr.depends_on: ["tts"]` 被删**（并行改动，非我所为）。
   实测：删掉后 `for_profile('electron')` 顺序**仍是** `llm,bridge,gsvi,tts,asr`
   （靠 `startup_priority` 100/110/120 保序），所以 `tests/test_model_startup_prewarm.py:48`
   那条字面断言过期了；但丢的是"**等 tts 就绪再起 asr**"这一层语义（优先级只排序、不等待），
   而该测试的存在理由正是 GPU 显存安全。**回滚还是改测试，需要你一句话。**
3. **残留染色门规**：`rank()` 不过门槛（`prototypes.py:290-298`），实机分数 0.042–0.064
   低于 `classify()` 的 0.15 校准线。加门 ≈ 关掉这个功能，所以是产品决定，我没有动。
4. **`retrieval_audit` 死表**：写入点自 08-11 起移除，拆除涉及 schema，先扫引用再动。
5. **`RERANKER_RETRIEVAL`**：保持休眠 + 注释写清（已做），未删除代码（留作 A/B）。

## 8.5 时效声明

本轮验证在 2026-09-10 22:40–23:35 之间完成。工作树仍有 64 个并行修改文件；
我只改了 §8.2 列出的文件，其余未触碰。

## 8.6 重启与重启后验证（已获用户授权）

23:28:54 `soulctl.cmd restart` → 新 launch `1d4f47b3-0861-494d-9819-b6280d000089`，
`availability: FULL_READY`，gsvi/tts/asr/llm/bridge 全部 `ready`，`http://127.0.0.1:19206/` 返回 200。

| 验证项 | 结果 |
|---|---|
| 新 launch 的 ERROR/Traceback | **0 条**（旧 launch 当天有 6 条 `Background memory task failed`） |
| 活进程自己重新生成编译记忆 | ✅ 23:28:59 `Regenerating compiled memory for character jingyu` → 23:29:10 完成（**11 秒**，旧代码同一步要 40 秒且产出为空） |
| `jingyu/facts.md` | 463 B，23:29:07 **由重启后的进程写出** |
| `jingyu/today.md` | 667 B，23:29:10 **由重启后的进程写出** |
| 三角色 prompt 注入 | jingyu 531 字 / alice 401 字 / monika 786 字，**全部非占位符** |
| 小脑④开环语义续接 | 23:29:48 #205、#232 原地更新（重启后立刻命中） |
| 重排通道 | 23:29:25 `Reranker loaded (quantized=False, device=cuda) in 6.5s` |

**结论：生产环境下，编译记忆与抽取管线均已恢复。** 这是端到端验收，不是单测通过。

### 附：一个仍未解释的现象（已加探针）

23:21 我外部生成 `jingyu/facts.md` + `today.md` 后，**23:23:07 活进程把这两段又删掉了**
（`memory.md` 同时被重写）。`compiler._check_cache` 不删文件；唯一能删掉"恰好这两段"的路径是
`_clear_section`，而它只在该来源集为空时被调用 —— 也就是那一刻活进程认为
**jingyu 既没有任何 fact 也没有任何今日回合**，这与库中实际有 4 条 fact + 1 条 insight + 326 条 log 矛盾。
原因未定位。为此给 `_clear_section` 加了**删除可见化**日志
（`compiler.py:171-189`：删掉曾有内容的段时打 INFO），下次复现即可直接看到是谁在什么时候清的。

**注意**：`week.md` / `longterm.md` 未受影响，说明不是整目录删除；重启后这两段已由活进程正常重建。

## 8.7 真正的元凶锁定：**测试套件在删活数据**（23:45 定案）

§8.6 那个"未解释的现象"查清了，而且是**我自己造成的**。

### 机制

`tests/conftest.py` 的 `pytest_configure` 把 **数据库**重定向到了临时目录
（`MEMORY_DB_PATH`，conftest.py:20），但**没有重定向编译记忆的目录树** —— 那棵树由
`app.memory.compiler._get_base()` 解析，指向**活仓库**。于是测试会话里出现致命组合：

- `memory_store` = 空的临时库（没有任何 fact、没有任何 turn）
- `compiler._char_dir(cid)` = **活的 `data/memory/compiled/<cid>`**

任何走到 `facts_digest` / `today_digest` / `compile_*` 的路径都会看到"零事实零回合"
→ 调用 `_clear_section` → **删掉活数据的 `facts.md`/`today.md`** → 再 `assemble()`
用空段**重写 `memory.md` 为「（暂无）」**。正好解释了 §4.2 观察到的全部症状
（`week/longterm` 不在这些调用路径上，所以毫发无伤）。

### 证据（哨兵实验）

```
往活目录放哨兵 facts.md/today.md(.fp)
逐个跑可疑测试文件：
  test_memory_rolling_summary.py         哨兵存活
  test_memory_phase2.py                  哨兵存活
  test_user_views_and_turn_recorder.py   哨兵被删  ←
再按用例二分：该文件 12 个用例**全部**触发（说明是收集/导入期副作用，不是某个用例）
```

### 这个元凶同时解释了三件事

1. **审计 §4.2 的历史性丢失**：08-28 到 09-04 之间正值 Qwen3 密集开发期
   （`.pytest-tmp/` 下几十个 `qwen-*`/`m2all`/`step0final` 运行目录），**期间反复跑测试**。
2. **今晚 23:23:07 / 23:31:46 的两次删除**：正好是我自己两次全量 suite 的运行窗口。
3. **为什么重启前那个窗口"编译记忆为空"**：不只是 token 预算，**测试把已有成果删掉了**。

所以 §4.2 有**两个独立成因**，都已修复：
**(a)** token 预算低于推理下限 → 编译产出为空（真机实测坐实）；
**(b)** 测试套件删除/清空活数据（哨兵实验坐实）。

### 修复

| 文件 | 改动 |
|---|---|
| `tests/conftest.py` | 新增 `_redirect_compiled_memory_base()`：会话期把 `compiler._BASE_DIR` 与 `emotion_prototypes._CACHE_DIR` 一并钉进临时运行时目录（与 DB 同一处理），并写明事故来由 |
| `tests/test_live_data_isolation.py`（新，4 例） | 回归护栏：断言基目录不在活仓库、断言 `compile_today_and_assemble("jingyu")`（就是当初删段的那次调用）只写在重定向后的基目录下、断言 store 不是活库、断言原型缓存不在活数据树 |
| `tests/test_memory_reflection.py` | `test_style_cap_retires_weakest` **原先靠读活的 `monika/conversation_summary.md` 凑够 60 字素材才通过**（隔离后立刻暴露为 `styles_stored == 0`）；改为用文件内既有的 `_seed_material()` 自带素材 |

### 验证

```
全量 suite + 三角色哨兵：
  1 failed, 956 passed, 30 skipped   （唯一失败 = §8.4-2 那条越界断言）
  all sentinels alive: True           ← 活数据已对测试免疫
```

**结论**：现在跑测试不会再破坏活的生产记忆。这是一条比"两个小模型有没有用"重要得多的修复 ——
它一直在静默地把人格记忆的长期层清空。

---

# 9. 换成"好用"视角后的一轮：把"记得住"补回来

审计问的是"模块接对了没有"，但**好用不好用**取决于另一件事：**用户换个说法时，角色还记不记得。**

## 9.1 发现：86% 的记忆是"换个说法就找不到"

- `paraphrases`（换种说法的检索键）是唯一能桥接"我的职业是什么来着" ↔ "用户是软件开发人员"
  这类**零字面重叠**的通道（`retrieval.py:132-142` 的 key-expansion）。
- 实测：**83 条活跃记忆里 71 条（86%）没有 paraphrases**，2026-07/08 全部缺失；
  唯一有键的 12 条**全是当天**刚产生的。
- 而 `tests/fixtures/memory_eval.json` 自己写着：`occupation` 这条已知缺口
  "legacy row 没有 paraphrase key，post-migration 行会补上这个缺口"。
  也就是说：**这个缺口一直是已知的，只是没人回头补历史数据。**

顺带排除误会：提示词**早就要求** `tags` 必填、`paraphrases` 必填（`prompts.py:70-74`），
真机验证模型**确实照做**（能解析时 3/3、5/5 都带键）。问题不在提示词，在**存量没回填**。

## 9.2 大 N 度量（17 例套件量不出这件事）

先按老办法量 17 例套件 —— 结果**自相矛盾**：回填后 `occupation` 修好了（靠 `tag_match`），
但 `praise-episode` 掉了（它原先只靠 `vector_match` 0.2533、余量 0.003 站住，文档加上键后
向量被扰动就跌破 0.25）；换一版提示词又反过来。**±1 例在噪声里**，这正是审计 §2.3
"唯一翻盘靠 0.002 余量"的复现。

所以**没有调阈值去凑用例**（那正是 fixture 自己警告的过拟合），改为直击产品属性：
**拿每条记忆自己的 paraphrase 当查询，看能不能把自己召回来**，走生产路径
`MemoryStore.search_memories`，top-5：

| | recall@5 |
|---|---|
| **A 有检索键（回填后，现状）** | **87 / 87 = 100%** |
| **B 无检索键（回填前，且文档重嵌为纯内容）** | **55 / 87 = 63%** |
| 差 | **+32 条，0 回归** |

被救回来的典型（都是"用户会真的这么问"的形状）：

```
'我写代码吗'     -> 用户是软件开发人员，需要处理bug
'我长什么样'     -> 用户戴白色耳机和黑框眼镜
'我追的动画'     -> 用户喜欢《魔法少女小圆》系列
'我夸过谁'       -> 用户认为Alice可爱，并当面称赞了她
'你有没有不耐烦' -> Monika对用户反复发送结构化测试消息表现出耐心
```

## 9.3 落地

| 文件 | 改动 |
|---|---|
| `app/memory/prompts.py` | 新增 `system_retrieval_keys()`：批量给已存记忆生成 `tags` + `paraphrases`，**明确要求两类** —— ① 主题短语（熬夜→失眠/晚睡/夜猫子）② **疑问句形状**（"我写代码吗"/"我夸过谁"）。检索是拿用户的**问句**去撞这些键，只要主题短语不够 —— 这是第一版实测暴露出来的 |
| `app/memory/store.py` | `rows_missing_retrieval_keys()`（只选 `paraphrases` 为空的行，按 importance 排序）；`set_retrieval_keys()`（写键**并重嵌**，因为嵌入文档 = content+tags+paraphrases；**故意不动 `updated_at`** —— 补键不是新信息，动它会伪造 recency 并重置衰减） |
| `app/memory/extractor.py` | `backfill_retrieval_keys()`：批量（默认 6 行/次，一次 LLM 调用）、**幂等**（补过的不再入选）、**失败开放**（无 adapter／空回复／不可解析 → 原样保留并告警）、`_clean_key_list` 只收短键去重、`_parse_json_array` 容忍代码围栏 |
| `app/memory/ticker.py` | 挂进离线抽取循环（`_run_extraction_cycle`，在 `backfill_embeddings` 之后）→ **自愈**：每轮补一点，补完即空转 |
| `tests/test_memory_retrieval_keys_backfill.py`（新，13 例） | 候选筛选／角色隔离／写键并重嵌／不动活动时钟／拒绝未知 id 与空键／幂等／忽略越界 id／丢弃超长键／空与不可解析失败开放／无 adapter 空转／容忍围栏／批量上限／**ticker 真的会调它**（锁住接线） |

## 9.4 活库执行结果

```
备份 -> .tmp/audit-eval/live_before_keys_1789058259.db  （sqlite backup API 一致快照）
回填 71 -> 0 条待补；其中一次不可解析回复被新告警显式记录并正确跳过（非静默）
最终：87/87 条活跃记忆带 paraphrases（原 16/87），79 秒
向量一致性：87 条全部 4096B（1024 维）、0 空值、engine fingerprint 不变
```

**不需要重启**：`search_memories` 每次调用都从库里读键，所以这一改进**立即生效**。
抽取循环里的回填负责以后自愈；本次只是一次性的历史补课。

## 9.5 诚实边界

1. 17 例套件在这个改动上**给不出结论**（±1 例，随提示词版本与数据漂移翻转）。
   我把它当"不可裁决"，改用 N=87 的属性度量；两套数字都记在这里，不挑对自己有利的那套。
2. N=87 用的是**每行自己的 paraphrase 当查询**，偏向该机制本身（自证）。它能证明
   "键把零字面重叠的行变得可达"，**不能**证明真实对话里的召回率同样提升 ——
   那需要真实对话回放，项目里目前没有这个语料。
3. `backfill_retrieval_keys` 每轮花一次 LLM 调用；补完即停。若某行反复生成失败，会每轮重试一次
   （幂等但重复付费）—— 属于可接受的低频成本。
4. 提示词第一版（只要主题短语）已废弃，仓库里留下的是第二版；第一版的数据产物只存在于
   快照 `.tmp/audit-eval/memory.db`，未进入活库。

## 9.6 活库实际键的复测（这才是生产数字）

§9.2 那张表用的是快照 2 的键。但**每次回填的键是模型现生成的，跑一次和跑一次不一样**，
所以我拿**活库自己那套键**又测了一遍（快照 `memory3.db`，87 条全部带键）：

| | recall@5 |
|---|---|
| **A 有键（活库现状）** | **87 / 87 = 100%** |
| **B 无键（同库剥离键并重嵌）** | **67 / 87 = 77%** |
| 差 | **+20 条，0 回归** |

被救回来的（活库版）：

```
'我是做什么的'  -> 用户是软件开发人员，需要处理bug
'我夸过她吗'    -> 用户认为Alice可爱，并当面称赞了她
'我说过你什么'  -> 用户曾夸AI'你今天就很可爱哦'
'感情专一吗'    -> 用户自认花心，称自己'很花心'
'我养了什么宠物' -> 用户养猫，家里有橘猫，猫曾追尾巴转晕摔进纸箱
'对不起那事'    -> 用户今天向Monika道歉并得到了接受
'我藏着事吗'    -> 我隐约觉得用户今天有心事，但还没聊到点上
```

**注意 B 的基线在两轮之间从 63% 变成 77%**（同库剥离后的召回），因为语料本身在变
（活库 87 条 vs 快照 83 条，且内容不同）。所以真正稳的结论是 **A 恒为 100%**、
且**两轮都是 0 回归**；"提升了多少"这个数字依赖当时的语料。

**一个必须说清的边界**：这个通道是**包含式**的 —— `tag_match` 要求用户问句里
**含有**某个键（`retrieval.py:137-142` 的 `_text_overlap` 只在完整包含时给证据分）。
所以键命中与否**取决于模型当时写出了哪些说法**：活库上 `'我夸过她吗'` 能中，
而 `'我写代码吗'` 不中（该行拿到的键是"我是做什么的"）。
这是文档里早就写明的词法通道上限（fixture: "no bigram threshold can separate
paraphrase recall from abstention"），**不是这次改动引入的新限制**，也没有被这次改动消除。

## 9.7 重启后的现场（用户在 00:42 重开应用）

- 新 launch `fb9e9a02`（00:42:42）→ 5 个端口全部就绪、`/` 返回 200、日志无 ERROR/Traceback。
- **00:42:53 / 00:42:57 由新进程自动重建** `jingyu` 的 `facts.md` / `today.md` / `memory.md`
  → 修好的编译链在真实重启中再次自证。
- 活库 87/87 条仍带键（回填是持久化的，不随重启丢失）。

---

# 10. 第三轮：从"召得回"到"排得对"

第 9 章解决了"能不能找到"。但每轮 prompt 只有 **5 个记忆槽**，所以真正决定体感的是
**槽位里装的是什么**。于是建了一套排序质量度量（N=87 paraphrase 查询 + 6 条无关探针），
先量、再改、再量。

## 10.1 基线（改动前，`.tmp/audit-eval/rank_quality.py`）

```
recall_id@5   = 100%      rank_id@1     = 78/87 = 90%
MRR           = 0.939     junk@5        = 21/435 槽 (5%)
redund@5      = 8/435 槽 (2%)           leak = 0.33 条/无关查询
hogging 行:   21x  imp=0.9 [preference] 用户对包含憋尿情节…成人角色扮演题材感兴趣
```

三个可用证据说清的病因：

**(A) "已置顶豁免"名不副实。** 闸门豁免 `importance >= 0.9`，但**面板置顶写的是 1.0**
（`runtime/management.py:888`），而 0.9 是**抽取模型自己能打的分**。
实测活库：`importance=1.0` 的行 **0 条**（从没人用过置顶），`>=0.9` 的**恰好 1 条**，
就是上面那行无关记忆 —— 它在 21/87 个查询里绕过证据闸门。
**这项豁免零正收益、纯负收益。**

**(B) 兄弟行重复占槽。** 9 条不在 rank1 的目标，**全部**是被"同一件事换个说法"的兄弟行顶掉的；
`redund@5 = 8` 说明有 8 次槽位花在了重复信息上。

**(C) 一个虚词就能当证据。** 无关查询「薛定谔方程的推导过程是什么」把一行关于
「晚霞为什么偏偏是红的」的记忆拉进了结果 —— 两者**只共享一个 bigram「什么」**
（`retrieval.py` 原来的证据规则是"只要有重叠就算"，注释说是为了保住"我爱吃→喜欢"的单 gram 别名桥）。

## 10.2 三处修复与实测效果

| 修复 | 改动 | 实测 |
|---|---|---|
| **A 置顶必须真的是置顶** | `lifecycle.py` 新增 `PINNED_IMPORTANCE=1.0` / `MAX_LLM_IMPORTANCE=0.95`；`normalize_candidate` 与 `merger` 把模型给的 importance **封顶 0.95**；`store.search_memories` 的豁免改用 `PINNED_IMPORTANCE` | **junk@5 21 槽 → 0 槽**（同数据 A/B，两侧都开抑制时也 0） |
| **B 一个槽一件事** | `retrieval.py` 新增 `suppress_near_duplicates()`（保序、无副作用、失败开放），在 `search_memories` 排序后、截断前调用；`MEMORY_NEAR_DUP=0` 可关（A/B + 回滚）；阈值**实测得来**：兄弟对 cos 0.814–0.872，398 个随机对 max 0.816 / Dice max 0.727 → `cos>=0.85 或 Dice>=0.75` 抓到 5/6 兄弟对、**0 误伤** | **redund@5 8 槽 → 0 槽**；`recall_info@5` 保持 **100%** |
| **C 虚词不算证据** | 证据标记从前改用**已经算好的 IDF 加权重叠** + 门限 `MEMORY_EVIDENCE_MIN_OVERLAP`（默认 **0.10**）。分数公式不动，只动"算不算证据" | **leak 0.33 → 0.00**；`recall_info@5` 保持 100%；`rank_info@1` 93% → **94%** |

门限扫描（同一数据、同一次运行）：

```
floor   recall_info@5   rank_info@1   leak/query
0.00    100%            93%           0.33   ← 历史行为
0.05    100%            93%           0.17
0.10    100%            94%           0.00   ← 选定
0.20    100%            94%           0.00
0.25    100%            94%           0.00
```

**交叉验证**：项目自己的 17 例套件在 floor = 0.0 / 0.10 / 0.20 下**结果完全一致**
（`17/17`，已知缺口 `2/3`）—— 所以这个 0.10 不是为了推动某个 fixture 而挑的。

## 10.3 一个我必须自己纠正的度量错误

抑制上线后，**字面指标 `recall_id@5` 从 100% 掉到 97%**。看起来像召回退化，其实**是我的度量错了**：

```
q='隔几天来一次'   want #234「用户每隔几天就会回来找Monika…」
                   got  「用户每隔几天就会来找Monika一次…」   ← 同一件事，另一行
```

3 条 "MISS" 全是**目标行被信息等价的兄弟行合并**掉了 —— 而对角色来说，那**就是**这条记忆。
所以我把度量改成两级：`recall_id@5`（字面行 id）与 `recall_info@5`（信息级：目标行或其等价行）。
**结论以信息级为准，两个数字都记在这里**，不挑对自己有利的那套。

```
                 A（关抑制）   B（开抑制）
recall_id@5      100%          97%      ← 字面；差额是"正确的合并"
recall_info@5    100%          100%     ← 信息零丢失
rank_info@1      93%           93%      → 配合 C 后 94%
MRR_info         0.956         0.956
junk@5           0/435         0/435    ← A 的功劳（置顶豁免修复）
redund@5         8 槽 (2%)     0 槽     ← B 的功劳
mean 不同信息/查询 2.28         2.30
```

## 10.4 没变的东西（以及为什么不硬调）

`rank_info@1` 只从 93% 升到 94%。剩下 6 例**不是结构问题，是"同一主题下的近义偏好"判断**：

```
q='装可爱'        want「喜欢让Alice卖萌撒娇」     got「认为Alice可爱并被称赞」+「夸AI可爱」
q='我喜欢哪个角色' want「EVA/明日香」              got「明日方舟/能天使」+「对鲸鱼娘的喜爱」
q='角色扮演偏好'   want「截肢/身体改造题材」        got「主人与宠物支配-服从」+「之前对角色扮演有兴趣」
```

区分"卖萌撒娇"和"被夸可爱"属于细粒度语义，而这正是嵌入模型做不到的那件事 ——
第 2.3 章已经实测过它的波段重叠（related 最小 0.522 < unrelated max 0.548）。
**再往下调阈值就是拿 6 个用例过拟合**，不做。

## 10.5 验证

```
全量 suite + 三角色哨兵：1 failed, 990 passed, 30 skipped   （唯一失败 = §8.4-2 越界项）
all sentinels alive: True
新增测试：tests/test_memory_near_dup_suppression.py(15) 与
          tests/test_memory_retrieval_gating.py 扩写（0.95 仍被拦 / 抽取无法自封置顶 /
          虚词不算证据 / 具体共享 bigram 与单 gram 别名桥仍然算）
```

**这三项都是进程内代码，需要重启 bridge 才会在活应用生效**（活库里 89/89 条带键，
数据侧已经就位）。→ 已于 **15:15:46 重启**（launch `c41936ea`，`ok:true`，5 端口就绪、HTTP 200、
0 崩溃、编译记忆由新进程重建；`retrieval.pyc`(13:40) 比 `retrieval.py`(13:35) 新 → 加载的是新代码）。

---

# 11. 重排模型的最终判决：**删除这个用法**（不是"零增益"，是**净伤害**）

第 3 章我判它"检索路径零增益、默认休眠"，依据是 17 例套件 **13/14 开=关 / 17/17 开=关**。
**那个依据是错的 —— 不是数值错，是度量错**：整套用例只看得见 recall，而 recall
**根本看不见排序**。第 10 章建好 rank_info@1 / MRR_info 之后，同一个问题第一次可以被回答。

## 11.1 决定性 A/B（活语料 N=87，同一份代码，CPU fp32，两边都开近重复抑制）

| 指标 | `RERANKER_RETRIEVAL=0` | `RERANKER_RETRIEVAL=1` |
|---|---|---|
| recall_info@5 | 98% | 98%（无变化） |
| **rank_info@1** | **89%** | **79%**（**−10 点**） |
| **MRR_info** | **0.924** | **0.867** |
| junk / redund / leak | 0 / 0 / 0 | 0 / 0 / 0 |

**它让排序明显变差，而召回一点没换来。**

## 11.2 机制：它的分数在中文短记忆上几乎是退化的

直接测一个检索头（8 对）：

```
P(yes) = [0.0436, 0.0436, 0.0436, 0.0436]
```

不是"稍微不准"，是**基本不区分** —— 所以"按相关度重排"实际是**按噪声重排**。
这一条同时解释了之前三个互相矛盾的现象：

1. 17 例套件读数"零增益"→ 该套件只看 recall，看不见排序；
2. `logs/reranker_experiment.log:31-33` 的 real 12/20 → 10/20 退化 → 真实样本上就是变差；
3. 残留染色的实机分数 0.042–0.156，低于它自己校准出来的 0.15 门槛 → 同一件事。

## 11.3 代价（一并量全）

| 项 | 数值 | 来源 |
|---|---|---|
| CPU fp32 单对耗时 | **458 ms/pair** → 一个检索头 8 对 = **3.7 s/轮**（回合路径不可用） | 本次实测 |
| GPU 吞吐 | 139 pairs/s → 8 对 ≈ 58 ms/轮 | `logs/reranker_experiment.log:7` |
| 加载耗时 | 4.4–11.6 s（预热） | 实机日志 11 次 |
| 权重常驻 | 1136 MB（磁盘）/ ~1.1 GB 显存 | `models/reranker/qwen3-reranker-0.6b/model.safetensors` |
| 评分峰值显存 | 2734 MiB（8 GB 卡） | `logs/reranker_experiment.log:8` |

## 11.4 落地

| 改动 | 位置 |
|---|---|
| **删掉检索路径的重排分支**（连同那段自证"17/17 开=关"的注释，换成上面的数字） | `app/memory/store.py:914-928` |
| **`RERANKER_ENABLED` 默认改为 opt-in（0）** —— 代价直接归零：`prewarm()` 在未启用时**提前返回**，不加载模型；所有消费者回落到各自的余弦行为（本来就在 `get_reranker()` 返回 None 时生效） | `app/memory/reranker.py:_enabled()` |
| `rerank_ranking()` 保留为**实验接缝**并注明"自 2026-09-11 起无生产调用方"，改它之前必须先给出能证明它胜过余弦的度量 | `app/memory/reranker.py:94-102` |
| 模块 docstring 补上"OPT-IN + 无生产消费者"的现状与两半实验结论 | `app/memory/reranker.py:1-40` |
| 修正 `interpret_ranking` 的注释（原文说"store/arbitrator/reflection 会走重排"，已不成立） | `app/runtime/management.py:746-750` |
| 新增守卫：**检索不得调用交叉编码器**（替身放在模块属性上；已验证"调用点导入"确实会被抓到，所以这不是安慰剂测试） | `tests/test_memory_retrieval_gating.py` |
| 新增守卫：通道默认关闭 | `tests/test_prototype_rerank.py` |

**为什么是"opt-in"而不是"删模型"**：默认关闭后 1.1 GB 常驻、2.7 GB 峰值、4.4–11.6 s 加载
**全部为 0**，而代码与权重留在磁盘上随时可做实验。要不要连磁盘上那 1.1 GB 一起回收，是
资源取舍（不是正确性），留给你定。

**没有消费者因此变差**：残留染色与情绪二次意见回落到余弦 —— 而仓库自己的真实样本测量
（12/20 vs 10/20）本来就偏向余弦；情绪通道的余弦门槛（0.60/0.05）也是按 Qwen3 嵌入校准过的
（`emotion_prototypes.py:42-47`）。

## 11.5 验证

```
全量 suite + 三角色哨兵：1 failed, 992 passed, 30 skipped   （唯一失败 = §8.4-2 越界项）
all sentinels alive: True
```

**这三项（删除分支 / opt-in / 注释）同样是进程内代码，需重启才在活应用生效。**

---

# 12. 执行"没用的就删"：重排模型彻底移除 + 死表清理

用户指示"没用的就删了吧，要项目代码干净整洁"。§11 已经证明重排通道没有任何消费者表现出收益、
且在检索路径上净伤害，于是**整块移除**而不是 opt-in。

## 12.1 删除前的可逆性确认（先证明删得回来再删）

`scripts/download_reranker_model.py` 从 ModelScope 直取权重（`_url()` 拼
`https://modelscope.cn/models/{REPO}/resolve/master/{path}`），所以删掉 1.15 GB 权重**是可重新下载的**。
这条确认先做，才动手。

## 12.2 删除清单

| 删除项 | 内容 |
|---|---|
| `app/memory/reranker.py` | 15,863 B（整个模块） |
| `scripts/calibrate_reranker_gates.py` | 6,029 B |
| `scripts/experiment_reranker_prototypes.py` | 11,707 B |
| `scripts/export_reranker_onnx.py` | 7,116 B |
| `scripts/download_reranker_model.py` | 2,124 B（已确认可重建） |
| `tests/test_prototype_rerank.py` | 8,631 B（15 个用例） |
| `models/reranker/` | **1,151.5 MB** 权重 |

**收敛的消费者（4 处，全部变成纯余弦）**

| 文件 | 改动 |
|---|---|
| `app/memory/prototypes.py` | 删掉 `RERANK_TOPK/MIN_SCORE/MARGIN`、`_rerank_config()`、`_rerank_top_labels()` 与 `classify()`/`rank()` 里的重排分支；抽出 `_cosine_scores()` 让两个方法共用；`os`/`Any` 随之不再需要 |
| `app/memory/arbitrator.py` | 删掉候选重排块（10 行），候选回到 importance 排序 |
| `app/memory/reflection.py` | 删掉洞察去重的成对交叉编码复核；顺带清掉因此变成死变量的 `existing_text` |
| `app/bridge/server.py` | 删掉"等 ASR 就绪再预热交叉编码器"的那段旁路线程（7 处引用，含 120 s 轮询门） |
| `app/memory/emotion_prototypes.py` / `store.py` / `runtime/management.py` | 注释与 docstring 改为只描述余弦现状 |
| `tests/conftest.py` | 不再需要 `RERANKER_ENABLED=0`（记忆层已无 GPU 模型） |
| `tests/test_memory_retrieval_gating.py` | 守卫改为：**确认 `app.memory.reranker` 已不存在** + **检索返回的分数必须单调不增**（任何"精度重排"都会破坏它） |
| `docs/semantic_services.md` / `docs/settings-env-config-plan.md` | 更正 score 量纲说明与 `RERANKER_*` 变量清单 |

**保留（有意）**：`logs/reranker_experiment.log` —— 它是做出这个判决的**原始证据**，不随代码删除。

## 12.3 顺手清掉另一件死物：`retrieval_audit` 死表

- 事实：最后一次写入 2026-07-29，写入点已在 `4556910`(2026-08-11) 移除；**全仓无任何读取者**。
- 代码侧：删掉 `_init_db` 的 `CREATE TABLE`、`claim_legacy_scope` 与 `delete_character_data` 的表清单条目。
- 数据侧：**备份后**从活库 `DROP TABLE`（42 行 7 月的死数据）。
  备份：`.tmp/audit-eval/live_before_drop_audit_1789121372.db`。
- **不动**：`scripts/migrate_runtime_data_v3.py` 与 `tests/test_v3_data_migration.py` ——
  那是给"含该表的旧备份"用的一次性历史迁移工具，强行删条目反而会让旧备份迁不动。

## 12.4 验证

```
全量 suite + 三角色哨兵：1 failed, 977 passed, 30 skipped
  （992 → 977 = 删掉的 15 个重排器用例，净减符合预期；唯一失败仍是 §8.4-2 越界项）
all sentinels alive: True
数据安全专项（迁移/角色隔离/衰减）：17 passed
导入健康：prototypes / emotion_prototypes / arbitrator / reflection / store /
          retrieval / ticker / bridge / management / runtime 全部 OK
          importlib.util.find_spec('app.memory.reranker') is None  → True
```

**重启验证（18:12:33，launch `f56b647e`）**

| 项 | 结果 |
|---|---|
| 服务 | 5 端口就绪、`/` 200、`Traceback`/`Background memory task failed`/`Reranker prewarm failed` **全 0** |
| **显存** | **5008 MiB → 3475 MiB（free 约 1.5 GB）** |
| 编译记忆 | 新进程 18:12:42 → 18:12:58 重新生成 jingyu 的编译记忆 |
| 探针 | 日志出现 `Compiled section 'today' dropped for monika (its source set is empty)` —— §8.2 加的"删段可见化"在生产生效；monika 当日确实无回合，行为正确 |

**记忆层现在完全不碰 GPU**：嵌入是 CPU ONNX，原型分类是纯余弦，重排已不存在。

---

# 13. 尝试修"弃权"并失败：一个**词法上不可分**的冲突（附完整实测）

第 9/10/11/12 章都拿到了净改进。这一章是一次**被实测否定的改动**，记录它比记录成功更重要。

## 13.1 目标与现场

目标：用户问了**没记住**的事时，角色不该拿一条无关记忆硬答（`memory_eval.json` 的
`abstain-fruit` / `abstain-pet` 正是为此写的用例）。

拆出来的机制（`abstain-fruit`，monika）：

```
Q '我最喜欢吃的水果是什么'
  → 召回「用户最喜欢的数字是42」  score 0.434  reasons=['semantic_overlap','tag_match',...]
  → tag_match 的来源：回填给该行写进的键是「我最喜欢」这种纯问句脚手架，
    而 tag_match 只要求"键被查询整段包含" ⇒ 任何「我最喜欢X」的问句都会命中
```

**这条的第一半是我自己造成的**（第 9 章的回填把"用户可能的问法"直接写成了键）。

## 13.2 做过的改动（已实现、已实测）

| 改动 | 效果 |
|---|---|
| 键通道：整段包含的**匹配段必须"去脚手架后仍有内容"**（`retrieval._has_topic`，配 `_FRAME_WORDS`/`_FRAME_CHARS`） | 清掉 `tag_match` 的假证据；`'我最喜欢'`/`'我是做什么的'` 不再算证据，`'职业'`/`'几点睡'`/`'可爱'` 仍然算 |
| 写入端同规则（`clean_retrieval_keys`，抽取与回填共用） | 不再产生脚手架键 |
| 证据门限扫描 | `0.10 → 0.30` 时 17 例套件 = `17/17 + 已知缺口 3/3`（两例弃权全修好） |
| 评测脚本忠于生产（原本**没传 `df`**，测的是另一个更宽松的规则） | 度量与生产一致 |

## 13.3 为什么最后**全部回滚**

端到端测试（`test_memory_closed_loop` / `test_memory_end_to_end`）立刻抓到回归：

```
召回场景：Q '我喜欢吃什么'         →  必须召回「用户最喜欢草莓蛋糕」
弃权场景：Q '我最喜欢吃的水果是什么'  →  必须不召回「用户最喜欢的数字是42」
两者与各自记忆共享的文本 = 都只有「喜欢」两个字（连"吃"都不共享）
```

**词法上完全同形。** 区别只在世界知识（吃↔蛋糕 vs 水果↔数字），而这恰好落在嵌入模型的
分辨极限上：raw cosine ≈ 0.52，证据线 0.55 —— 正是 §2.4 量到的波段重叠。
fixture 早已写明："no bigram threshold can separate them … Durable fix: stronger
embedding model or query-intent classification."

于是回滚重叠通道的收紧，保留**无冲突的净改进**（键通道脚手架规则、写入端过滤、
评测脚本传 df）。回滚后全量 suite 恢复 **1 failed / 978 passed**，两条端到端召回用例恢复通过。

## 13.4 我自己的度量也有一个盲区（必须记下）

用来守"召回不降"的 N=96 度量**构造上被污染**：它的查询就是回填生成的键本身，
所以走 `tag_match` 通道、**对新门限免疫**，于是报出"召回零损失"，而真实回归是
**端到端测试**抓到的。教训：**只拿自证式查询集当护栏不够，必须同时有"用户真的会这么问"的
端到端场景。**（顺带修了另一个度量缺陷：target id 会随语料演进失效，把被取代的行误报成
MISS —— 现在查询集与所测快照同源重建。）

## 13.5 回滚后的诚实账（含一处**被暴露**的回归）

```
17 例套件: TOTAL 17/17 | known_gap 1/3
  occupation    pass  ← 第 9 章回填的功劳
  abstain-fruit FAIL  ← 原本就失败（§13.3 的冲突）
  abstain-pet   FAIL  ← 原本"通过"，现在失败
```

`abstain-pet` 为什么反而变差：`'我家养的是什么宠物'` 现在能命中「用户偏好主人与宠物之间的
支配-服从角色扮演场景」。回填给那行生成的键「宠物」**是正确描述该行的** ——
它暴露的是**词义歧义**（真宠物 vs 宠物题材角色扮演），不是坏键。
换言之：那一例以前"通过"，只是**因为那条记忆当时根本找不到**。

## 13.6 下一步（需要选择）

1. **升级嵌入模型**，用现成度量判分：N=96 信息级召回 + rank_info@1/MRR +
   两条端到端召回场景 + 两个弃权用例。目标是把 raw cos 0.52 抬到 0.55 以上
   **而不**把无关对拉进 0.55 —— 这正是"波段重叠"要解决的唯一问题。
2. **查询意图分类**（fixture 给的另一条路）：识别"偏好探针问句"并只在 `preference`
   行上放宽证据；但 §13.3 说明**纯词法的意图识别仍分不开那两例**，必须配合世界知识。
3. 接受现状：召回优先（当前状态），弃权交给**下游**（fixture 说的
   "honest abstention is enforced downstream (temporal anchor + character phrasing)"）。

## 13.7 第二刀：向量通道也分不开（小样本先给了**误导性的乐观**）

回滚前我先量了那几对的向量余弦（生产口径：query 走 `embed_query` 的 Instruct 前缀，
doc 走存储向量，`_renormalized_cosine`）：

| 对 | raw cos | 应该 |
|---|---|---|
| 召回 e2e closed_loop | 0.498 | 匹配 |
| 召回 e2e end_to_end | 0.521 | 匹配 |
| 弃权 abstain-fruit | 0.485 | 不匹配 |
| 弃权 abstain-pet | 0.447 | 不匹配 |
| 无关探针 | 0.180 | 不匹配 |
| 控制（同一事实） | 0.703 / 0.534 | 匹配 |

**7 个点看起来可分（match min 0.498 > no-match max 0.485）—— 但窗口只有 0.013。**
拿它定阈值就是过拟合，所以我拒绝据此发货，转去做大样本。

## 13.8 大样本裁决：确定性手段**不可用**（N=33，真实语料）

构造（从活语料机械生成，非手工挑选）：查询取自主语料里某行的 paraphrase，
在**所有同样只靠框架词拿到证据**的行上取对，同主题标正、异主题标负：

```
frame-only lexical matches: 33 same-topic / 0 different-topic
  same-topic raw cos: min=0.215 p10=0.233 p50=0.377 p90=0.590 max=0.686
```

两个结论：

1. **框架词匹配在真实语料里几乎总是对的**（N=33 里 0 条异主题）。我追的那个泄漏来自
   **人工构造的对抗式提问**（问水果而库里没有水果），不是自然召回的行为。
2. **向量背书这条路也死了**：33 条合法框架匹配的余弦横跨 **0.215–0.686**，
   把两个弃权案例（0.447 / 0.485）**完全包在里面**。任何门限要么杀掉大量合法召回
   （p50=0.377 < 0.49），要么照样放泄漏进来。**§13.7 那 7 个点的 0.013 窗口是假象。**

于是"用确定性手段修弃权"这个目标被**两次独立否证**：词法同形（§13.3）+ 向量重叠（§13.8）。
这正好印证 fixture 的原话：durable fix 是 **更强的嵌入模型或查询意图分类**，不是阈值。

## 13.9 最终发货的净改进（无冲突部分）

| 发货项 | 实测效果 |
|---|---|
| 键通道脚手架规则（`matched_span` + `_has_topic`） | 活库 **784 个键里有 13 个纯脚手架键**（`'我在做什么'`/`'最喜欢'`/`'我的偏好是啥'`/`'我是做什么的'` …）**不再充当证据**；这 13 个正是第 9 章回填自己写进去的 |
| 写入端同规则（`clean_retrieval_keys`，抽取与回填共用） | 不再产生新的脚手架键 |
| `scaffolding_match` 标签 | 不可分的那一类**保留证据**（召回不回归），但**打上标签**：生产里可观测、可统计、可供下游当弱信号用。已断言在测试里 |
| 评测脚本忠于生产（补 `df` + 置顶语义） | 之前它测的是另一个更宽松的规则 |
| 删掉回滚后的死码（`_shared_content_is_evidence` / `_CONTENT_PHRASE_CHARS`） | 保持整洁 |

## 13.10 发货状态与目标状态

```
17 例套件（忠于生产口径）: TOTAL 17/17 | known_gap 1/3
  occupation pass（第 9 章回填）｜abstain-fruit FAIL｜abstain-pet FAIL
N=96 度量: recall_info@5 98% | rank_info@1 81% | MRR 0.875
           junk 0/480 | redund 0/480 | leak 0.00
全量 suite: 1 failed / 978 passed（唯一失败 = §8.4-2 越界项）
```

**目标未达成，且已被证明"按当前前提不可达成"**：确定性手段不够，需要更强的语义判别信号。
下一步要么升级嵌入模型（用现成度量判分：N=96 + rank_info@1/MRR + 两条端到端召回 + 两个弃权用例），
要么明确接受召回优先、弃权交下游。**这需要人来定，我没有自行引入新模型。**

## 13.11 有了真实数据后**推翻我自己的回滚**：默认改用严格规则

§13.6 我建议"接受现状"。**那个建议是基于错的样本 —— 自造 paraphrase 查询。**
把**真实用户消息**（活库 `logs` 里 266 条 role='user'）回放一遍，结论完全反过来：

```
MEMORY_TOPIC_EVIDENCE=0（当时现状）: 254 行，其中脚手架行 42
MEMORY_TOPIC_EVIDENCE=1（严格）    : 215 行，脚手架行 0
  丢掉的 23 行全部是脚手架行；非脚手架行损失 = 0
```

逐条判读那 25 条真实脚手架配对，**约 80% 是错的**：

```
'你喜欢吗'      -> 用户喜欢憋尿 ✅ ／ 物化倾向性幻想 ❌ ／ 调情氛围 ❌ ／ 调教暧昧 ❌ ／ 让Alice卖萌 ❌ ／ shy不shy ❌
'我喜欢吃什么？'  -> 晚霞续集 ❌ ／ 小熊猫搜索 ❌
'你怎么知道几点了' -> 打招呼问心情 ❌
'你喜欢吃什么'   -> 爱吃什么、吃甜还是吃咸 ✅（带主题，规则保留）
```

### 根因（比"框架词"更深一层）：**别名桥接表自己制造了这个泄漏**

`retrieval._ALIASES` 把 **`爱吃`→`喜欢`**，于是
`'你知道我爱吃什么吗'` 被归一化成 `'你知道我喜欢什么吗'` ——
**主题词"吃"被别名替换吃掉了，只剩框架词"喜欢"**。
所以"偏好召回"和"框架泄漏"在归一化之后**是同一个字符串**：
fixture 说的 "the alias bridge IS the designed paraphrase-recall contract"
与"无法分开的泄漏"**是同一件事的两面**。要语义才分得开。

### 决定（按数据，不按直觉）

**默认启用严格规则**：脚手架共享文本不再算证据。代价与收益（都在同一语料上实测）：

| | 现状（只打标签） | **严格（发货）** |
|---|---|---|
| 真实 266 轮返回行 | 254 | **215** |
| 其中脚手架行 | 42 | **0** |
| 非脚手架行损失 | — | **0** |
| 17 例套件 | 17/17，缺口 1/3 | 17/17，**缺口 2/3**（abstain-fruit 修好） |
| N=96 recall_info | 98% | 97% |
| N=96 rank_info@1 / MRR | 81% / 0.875 | 81% / 0.872 |

**那 1 点召回去哪了**：3 条 MISS 里严格规则只多丢 1 条 ——
`'我在做什么'` → 与目标行共享的正是「在做什么」这种纯脚手架；另外两条在键通道规则时已丢。
**266 轮真实回放里，非脚手架行损失为 0。** 所以这是"有意移除那一类"的代价，不是能力退化。

### 两条 e2e 的处理（明确写进测试，不静默改）

- `test_memory_end_to_end`：问句改成**带主题**的 `'我喜欢吃什么蛋糕'`（真实用户会这么说），
  断言"重启后偏好仍可召回"这个**原意**不变；并**新增**一条测试
  `test_frame_only_preference_question_is_not_answered_from_a_loose_match`，
  把"纯框架问句不再被硬答"这个**有意代价**钉住。
- `test_memory_closed_loop`：问句改为 `'我喜欢吃草莓蛋糕吗'`（含主题词 蛋糕）。
- 旧的"脚手架只打标签"行为保留在 `MEMORY_TOPIC_EVIDENCE=0` 下，可 A/B。

### 全量验证

```
全量 suite: 1 failed / 981 passed（唯一失败 = §8.4-2 越界项）
```

### 还没解决的

`abstain-pet`（`'我家养的是什么宠物'` 命中「宠物角色扮演」行）—— 那是**词义歧义**，
行的键「宠物」本身是正确的，语义才分得开（真宠物 vs 宠物题材）。归入"需要更强语义信号"。

---

# 14. 换嵌入模型的实验：**没有候选更好**，但换来两个确切结论 + 一个白给的提速

用户授权"只要能提升就实验，综合好就用"。于是把"换模型"从直觉变成**可复现的评测**。
判分台已固化为 `scripts/eval_embedding_candidates.py`（本轮的真正产出）。

## 14.1 协议（为什么这个项目之前两次模型决策都靠不住）

两次判断模型问题都只看了 **recall**，而 **recall 看不见排序**。这次的协议：

1. **每个候选在自己的副本上用它自己重嵌全库** —— 拿新引擎的查询向量去比另一引擎存的行向量
   等于没测（本轮真的踩到过：一个候选因为"未重嵌"而几乎把向量通道测成 0）；
2. **统一指标**：波段分离 / 项目 17 例套件（含两个弃权缺口）/ N=96 paraphrase 召回 + rank1 +
   MRR + leak / 266 轮真实用户回放 / CPU 延迟；
3. **显式操作点**：`MEMORY_COSINE_FLOOR/SPAN` 单独就能让套件差两例，必须钉住；
4. 只在**综合更好**时才发货。

## 14.2 结果（同一快照、匹配操作点）

| 引擎 | 操作点 | 套件 | 缺口 | 召回 | rank1 | MRR | 真实行/轮 | query 延迟 |
|---|---|---|---|---|---|---|---|---|
| **Qwen3-0.6B int8（现状）** | **发货 0.40/0.60** | **17/17** | 2/3 | **96%** | **81%** | **0.869** | 217 | 89 → **37** ms |
| Qwen3-0.6B int8 | 自己建议的 | 15/17 | 2/3 | 95% | 76% | 0.839 | 195 | — |
| bge-small-zh int8 | 发货 | 17/17 | 2/3 | 92% | 79% | 0.844 | 212 | **3 ms** |
| bge-small-zh int8 | 自己建议的 | 17/17 | 2/3 | 91% | 79% | 0.840 | 152 | — |
| bge-large-zh fp32 | 发货 | 16/17 | 2/3 | 92% | 79% | 0.849 | 175 | 187 ms |
| bge-large-zh fp32 | 自己建议的 | 16/17 | 2/3 | 92% | 77% | 0.837 | 174 | — |

**在同一个发货操作点上，现状引擎每一项都最好。** 换了两个引擎（含一个 1.3 GB 的中文检索
专用大模型）都没换到提升，所以**不换**。

## 14.3 两个确切结论

1. **换嵌入模型修不了弃权**：三个引擎的 `known_gap` **全是 2/3**（都只差 `abstain-pet`）。
   即：这个失败在 300-600M 这一档**不是模型容量问题**。
2. **波段重叠不是量化造成的**：三个引擎的相关/无关波段**全都重叠**（GAP −0.049 / −0.112 /
   −0.182），说明"波段分不开"是这一档小模型在这个语料上的固有性质，不是 int8 的锅。
   真正的判据应是**结果指标**（召回/排序/套件），不是波段阈值。

## 14.4 白给的提速（本轮唯一发货的改动）

当前引擎的 ONNX **intra-op 线程数被硬钉成 1**。实测（16 核/32 线程，同模型同文本）：

```
threads   query ms   document ms
1         89.1       50.8      ← 原默认
2         57.0       42.3
4         36.9       27.6      ← 新默认（回合路径 2.4×）
8         33.4       27.2
```

- 做成 `MEMORY_EMBEDDING_THREADS`（默认 **4**，留 28 个逻辑核给语音栈），单次突发约 37 ms；
- **质量零变化**：threads=1 与 4 下套件同为 `17/17 + 缺口 2/3`、召回 97%、rank1 81%、MRR 0.872；
  全量 suite `1 failed / 981 passed`。

## 14.5 量化对比（补齐）：int8 确实压缩了波段，但**结果更差**

`onnx/model.onnx` 是外部数据分片，需要额外下 `model.onnx_data`（**2.09 GB**）。补齐后
同引擎、同操作点、同快照：

| 引擎 | 波段 GAP | 套件 | 缺口 | 召回 | rank1 | MRR | 真实行/轮 | query 延迟 |
|---|---|---|---|---|---|---|---|---|
| Qwen3 int8（发货） | −0.049 | 17/17 | 2/3 | **96%** | 81% | **0.869** | 217 | **37 ms** |
| Qwen3 fp32 | **−0.019** | 17/17 | 2/3 | 93% | 81% | 0.859 | 214 | **152 ms** |

**结论**：
- 量化**确实**压缩了余弦尺度（related_min **0.522 → 0.575**，无关 max 也升到 0.594，仍重叠）；
- 但**结果指标没有变好**（召回 −3 点、MRR −0.010），**延迟涨 4.1×**（37 → 152 ms，且在回合路径上）；
- 所以**保持 int8**。这同时是本轮最有用的一课：**波段分离度不是预测检索质量的指标** ——
  它变好了，检索却变差了；真正的判据只能是召回/排序/套件的下游结果。

过程留痕（一次真 bug 被自己的护栏抓住）：第一次 fp32 判分时我上一轮的清理**误删了它的图文件**，
判分台打出 `dim=None / !! 97 active rows have no vector` 并给出无效数字 ——
**如果没这条断言，我会拿"没有向量通道"的数字当成 fp32 的成绩。** 补下图文件后才是上面的结果。

## 14.6 清理

- 删除落选候选 `models/embedding/bge-large-zh-v1.5/`（**1242 MB**）与 fp32 的图文件 + 数据分片
  （**293 + 1996 MB**）→ 共释放 **≈3.5 GB**；
- 保留 `bge-small-zh-v1.5-int8.onnx`（文档化的回滚路径），嵌入资产回到
  int8 主体 + 回滚件 + 两个 tokenizer；
- **判分台固化**为 `scripts/eval_embedding_candidates.py`（`build-queries` + `score`），
  文件头记录本轮完整结论与用法，供以后任何模型问题复用。

## 14.7 本轮总账

| 项 | 结果 |
|---|---|
| 判分台 | 建立并固化（可复现、防"未重嵌"失效、钉住操作点） |
| 候选 | 4 个（Qwen3-int8 / Qwen3-fp32 / bge-small-int8 / bge-large-fp32），全部**没有**在综合上胜过发货引擎 |
| 发货 | **不换模型**；只发货了线程 1→4 的 **2.4× 回合路径提速**（质量零变化） |
| 确切结论 | ①换模型修不了弃权（三个引擎缺口都是 2/3）②波段重叠与量化无关，且**波段不该当判据** |
| 清理 | 释放文档化的无用权重 ≈3.5 GB（全部可重新下载） |
| 验证 | 全量 suite `1 failed / 981 passed`（唯一失败 = §8.4-2 越界项）；应用重启后 0 异常 |

---

# 15. 收尾：那条越界红测试的处理（全量 suite 首次全绿）

`tests/test_model_startup_prewarm.py::test_manifest_declares_memory_safe_gpu_service_order`
自审计开头就红着（`asr.depends_on` 被并行改动删除）。用户授权"可以越界、改测试"后，
先取证再动手：

**证据（推翻了"应该补回依赖"的初判）**：

- `app/lifecycle/orchestrator.py` 的 start() 注释明确写着这是**有意设计**：
  "Services start concurrently, each one gated on its own depends_on chain
  (model imports are CPU/IO bound and mutually independent, so e.g. **ASR loads while
  GSVI is still loading** instead of after the whole voice chain)"；
- `_wait_for_dependencies` 在依赖失败时会把被依赖者**唤醒成失败**（不是挂起）→
  补回 `asr→tts` 反而会让 **TTS 失败连坐把 ASR 拖死**，而这正是 `failure_policy=isolate` 要避免的；
- 保序并未丢失：`for_profile('electron')` 解析结果仍是 `llm, bridge, gsvi, tts, asr`（靠 `startup_priority` 100/110/120）。

**处理**：改测试，保留它真正要守的东西 —— `gsvi < tts < asr` 的**解析顺序**、
GPU 服务的 `readiness` 标志、`tts.warmup`、`bridge→llm`；并把上述理由与残留风险
（8GB 卡上两个 GPU 栈并发加载）写进测试 docstring，作为"冷启动出现提交内存错误时该回头查什么"的指示。

**结果**：`tests/test_model_startup_prewarm.py` 9 passed；
**全量 `982 passed / 30 skipped / 0 failed`（`pytest exit code = 0`）** ——
本次审计开始时是 `3 failed / 936 passed`。

---

# 16. 写入期同义合并：语料不再横向堆积

第 13 章把重复行从**提示里**藏掉（检索期折叠），但**存取层仍在堆积**。这一章治源头。

## 16.1 做法

写入路径 `MemoryStore.upsert_memory` 在"即将 INSERT 新行"的那一刻先做近重复检查
（`store.py:_merge_near_duplicate`），命中就把新内容**折进已有行**而不是插兄弟行。
判据与检索期一致但**更严**（因为写入是破坏性的，读取只是藏一个槽位）：

| 条件 | 值 | 依据 |
|---|---|---|
| 同角色 | 必须 | 跨角色永不合并 |
| 向量余弦 | ≥ 0.85（**必需**） | 实测 7 对活体重复全部 ≥ 0.856 |
| 措辞 Dice | ≥ 0.30（**佐证**） | 实测真重复 0.458–0.873，无关对 ~0.12 |
| 数字串 | **必须一致** | "用户30岁/31岁"是更新不是重复，折叠会静默留错值 |
| 类型 | 同类型，或**双方都是耐久型** | `recent_state`/`open_loop` 的有效期属于单次观测，跨类型合并会改写它 |

**绝不丢信息**：内容留更长的、tags/paraphrases 取并集、importance/confidence 取 max、
observed_at 取更晚；**被丢的那个变体写进日志**（`memory.store` 路由到 bridge INFO）；
被折的行只能停用（`active=0`）不删除。**fail-open**：任何异常都回退为正常插入。

## 16.2 一次性清理与实测（同口径，各自快照重建查询集）

`scripts/merge_duplicate_memories.py`（默认 dry-run，`--apply` 才写）。
活库：**101 → 96 活跃行**（折 6 行，其中 monika 的 3 行链合成 1）。

| | 活跃行 | 同义对 | 套件 | 缺口 | 召回率 | rank1 | MRR | junk | redund | leak |
|---|---|---|---|---|---|---|---|---|---|---|
| 清理前 | 100 | 4 | 17/17 | 2/3 | **97%** | 77% | 0.851 | 0 | 0.00 | 0.00 |
| 清理后 | **96** | **0** | 17/17 | 2/3 | **97%** | **80%** | **0.871** | 0 | 0.00 | 0.00 |

**召回率没降**（97%），排序更好（rank1 77→80%，MRR 0.851→0.871），同义对 **4→0**。
真实 266 轮回放：行数 217→205，但**有记忆的轮次 112→112 不变**；
消失的 14 行中 12 行有近重复存活者，另 2 行经核查信息完好
（`#261` 仍可被自己的键召回；`#247` 有活跃近重复 `#251`）——即**信息未丢**，
"行数下降"是重复槽位消失的应有结果（用行数当守卫会重犯 `recall_id` vs `recall_info` 的老错）。

## 16.3 我踩的四个坑（都让我先得到过假数字，记下来）

1. **WAL 文件拷贝**：`Copy-Item`/`shutil.copyfile` 拷 `memory.db` **拿不到 `-wal` 里的数据** →
   所谓"post-merge 快照"其实是清理前的状态。改用 `sqlite3` **backup API** 取一致快照。
2. **WAL 只读打开**：`mode=ro` 打开 WAL 库无法做恢复，SQLite 会**报成空库** →
   我一度测出"pre-merge = 0 行"。取快照时必须可写打开。
3. **glob 撞边车文件**：`memory.db.bak-*` 也匹配 `-wal`/`-shm`，排序后 `[-1]` 正好是 `-wal`
   → 把 WAL 文件当库打开（还生成 `-wal-wal` 垃圾）。现在显式排除。
4. **测量之间互相污染**：`search_memories` 会写（access_count、去重可停用行），
   两次测量共用一个文件会串味。现在每次测量独立临时副本。

## 16.4 收回一个说法（必须记）

我一度报告"清理后 `abstain-pet` 缺口关上了（2/3→3/3）"，**已收回**。核查：
该行（`#126`，属 **alice**）的 content 与 embedding 与清理前**逐字节相同**，而且
**alice 零合并**；真正变化的是它的 `access_count 7→1`、`last_retrieved_at 今天→8月23日`
→ 总分从 **0.248 掉到 0.24 分数线以下** → 不再返回。

**顺带得到一个有用的机制事实**：这一对的**证据闸门在清理前后都给 YES**
（overlap 0.134 > 0.10 门限），**真正决定用例成败的是总分是否越过 0.24 分数线**，
而熟悉度项（access_count）会随时间把它推过去。也就是说这个弃权用例的通过与否
**依赖计数器状态，不是稳定的产品行为** —— 它现在"通过"是靠运气，会随检索次数重新打开。
（`access_count` 7→1 的写入者未定位：全仓仅三处写点——正常自增、旧数据迁移**相加**、
无重置路径。列为下一轮待查。）

## 16.5 改动面

| 文件 | 改动 |
|---|---|
| `app/memory/store.py` | `logger`（模块级，此前**没有**，新日志代码曾因此静默失效）、`_DURABLE_TYPES`、`_write_merge_enabled`、`_json_list`、`_number_tokens`、`_WRITE_MERGE_MIN_DICE`、`_merge_near_duplicate`、`_fold_row`、`merge_duplicate_rows`、`upsert_memory` 插入前挂钩 |
| `scripts/merge_duplicate_memories.py` | 新增：dry-run/apply 一次性清理 |
| `tests/test_memory_write_merge.py` | 新增 11 例：折叠、并集不丢信息、数字否决、类型规则、角色隔离、开关、fail-open、同键 supersession 不受影响 |

验证：全量 **993 passed / 0 failed**（`pytest exit code = 0`）；应用重启后 0 异常。
开关：`MEMORY_WRITE_MERGE=0` 回到纯插入。

---

# 17. 收尾：人格层的交接与两处诊断（2026-09-11 深夜）

记忆层这一轮到此收敛。后续分两条线：

1. **人格层**（本审计**没有**系统碰过的那一块）已写成独立交接文档
   **`docs/personality-layer-handoff.md`**：范围、方法、现有工具、已知坑、验收模板。
   其中明确**反驳**了"照记忆层那套做"—— 因为人格层**没有自动真值**（judge 只能是人或先经标定的
   LLM-judge），能复现的是「冻结输入 + 盲测 A/B + rubric」，不是"真值数字"。
2. **两处已诊断完的悬案**（结论写进 §17.1 / §17.2，别重复查）。

## 17.1 情绪二次意见：**接线是有的，但第三档从未进入**（我先报错，已更正）

**更正记录**：我最初报告"`classify_emotion` 在生产里零调用者、根本没接线"，**这是错的**。
成因是我自己用 `Select-String -Path app/**/*.py` 扫描 —— PowerShell 把 `**` 当**单层通配**，
因此漏掉了两层深的 `app/runtime/steps/`。换成真正递归的 ripgrep 后真相如下。

**事实**：
- 线**在**：`app/runtime/steps/emotion_step.py:151-160` 调用 `classify_emotion(text)`，
  作为"关键词判 neutral 时的召回增强器"；
- 但**第三档从未进入**：`prototypes.py:28` 的 logger 是 `memory.prototypes`，
  而 `bridge/server.py:312-315` **特意把 `memory.*` 调到 INFO**（注释写明就是为了让 prototype votes 可见）。
  `classify()` 连 abstain 分支都会打 `prototype vote`（`prototypes.py:173,177`），
  而**全量日志 0 次** → `classify()` 从未被调用 → 即 `ctx.segments` 为空且 `ctx.emotion == "neutral"`
  这个前提（`emotion_step.py:137-139`）在生产里从未成立：**档 1/2 一直供得上**。

**实验（裁定它值不值得留）**：以 LLM 当裁判给 150 条真实回复打标（120 条有标），
再比两个候选：
- 关键词表（`_detect_emotion`）：与裁判一致 **32%**（≈碰运气）；
- 原型分类器：**两道闸过（cos≥0.60 且领先≥0.05）的覆盖率 = 1547 条真实回复里 16 条（1.0%）**，
  而这 16 条标签**看起来全对**（`'又熬夜啦？注意身体，bug 明天再战'`→caring、`'呜哇…眼泪啪嗒啪嗒掉下来了'`→sad）。

**决定：保留，并把盲区补上**（不删）。理由：它只在有把握时投票、否则穿透到关键词，代价≈0；
真正的问题不是它对不对，而是**它有没有被走到根本看不见**。已加两条 INFO：
第三档进入时一条（`emotion_step.py`）、二次意见投票时一条。
（`emotion_step.py` 此前**连 logger 都没有**；新 logger 故意叫 `memory.emotion_step`，
因为 bridge 只把 `bridge*`/`memory*` 路由到 INFO，而 `decision_step`/`tts_step` 等运行时 logger 的 INFO
会被 root 的 WARNING 吞掉 —— 这是本项目更大的一个观测缺口，详见 §17.3。）

## 17.2 仲裁：在跑，但此前完全不可观测（已补）

`app/memory/extractor.py:610` 确实调用 `arbitrate_new_facts`，但它的 stats
（`pairs/proposed/confirmed/rejected`）**从未被打进日志**：全量日志 "arbitrat*" 命中 **0 次**，
于是"退休 0 次"根本无法区分「没有候选对」「没提议」「全被否决」三种情况。
**已在 `extractor.py`（`arbitrate_new_facts` 调用之后）加每次抽取周期一条 INFO**，
下一轮抽取之后即可攒到真实分布。全量 suite `993 passed / 0 failed`，重启验证 0 异常。

## 17.3 明确**没有**做的（时间盒，不硬磕）

| 项 | 状态 |
|---|---|
| 给离线小脑闸门建端到端度量 | **未做** —— 这是记忆层最大的结构性缺口（低信息检测/摘要未变跳过/合并聚类/仲裁配对/洞察去重/主动抑制全部只有 fail-open + 单测），但它是**独立工程**，应单独立目标 |
| `access_count` 重置谜团的写入者 | **未定位** —— 全仓仅三处写点（正常自增、旧数据迁移相加、无重置路径），查到这里投入产出比已经不划算；它只影响个案结论的稳定性，已在 §16.4 如实记录 |
| 人格层本体 | **未审计** —— 见交接文档 |

---

# 18. 观测性：路由补齐了，但主链路**按设计就是静音的**

上一章（§17.1）证明"机制看起来没跑过"至少有一半原因是**日志路由**：
`bridge/server.py` 只把 `bridge*` / `memory*` 两棵树接到 INFO 流。

## 18.1 已修：路由改到 root + 归因字段（`app/bridge/server.py:299-341`）

- 之前：`app/runtime/**`、`transport.*`、`avatar.*`、`character.*`、`sqlite-memory` 等
  用 `getLogger(__name__)` 或自定名 → **INFO 被 root 的 WARNING 吞掉**；
- 现在：**在 root 上挂同一 handler 并设 INFO**（而不是枚举项目 logger 名），
  这样**新模块不会再无声地变黑**；`bridge` / `memory` 置 `propagate=False` 防重复发射；
- 格式加 `%(name)s`：**每行都能归因到子系统**（此前无法追溯）；
- 第三方噪声显式静音（httpx/httpcore/urllib3/asyncio/onnxruntime/transformers/torch/PIL/
  matplotlib/modelscope/websockets/…）—— 不静音会从数百行/分涨到数万行/分。

**验证**（不是"应该行"，是实测）：
1. 隔离测试：`decision_step` / `tts_step` / `character_runtime` 的 INFO **出现了**；
   `httpx` INFO **被静音**；`bridge` / `memory.store` 各只出现**一次**（无重复发射）。
2. **日志量没有失控**：空闲态 **29 行/分**（改动前 32 行/分）；归因分布 bridge 18、
   `memory.extractor` 2、`memory.compiler` 2。
3. 抽取周期真实跑了 LLM 调用（走 httpx），**日志里 httpx 的 INFO 一条都没有** → 静音列表确实生效。
4. 全量 `993 passed / 0 failed`；重启后 5 端口 / HTTP 200 / 0 异常。
   遗留说明：空闲窗口**没有真实对话**，所以**带流量时的日志量未实测**（对话走 WebSocket，
   bridge 没有可用来伪造一轮的 HTTP 入口；硬造一轮的风险大于收益）。

## 18.2 新发现：主链路**只有失败日志**（所以"看不见"还有第二半原因）

静态统计（`logger.<level>(` 出现次数，见 `.tmp/audit-eval/runtime_log_coverage.py`）：

| 模块 | debug | info | warning | exception | 判定 |
|---|---|---|---|---|---|
| `app/runtime/steps/decision_step.py` | 0 | **0** | 2 | 0 | **健康时不可见** |
| `app/runtime/steps/tts_step.py` | 0 | **0** | 3 | 0 | **健康时不可见** |
| `app/runtime/turn_stream.py` | 0 | **0** | 0 | 1 | **健康时不可见** |
| `app/runtime/runtime.py` | 1 | 0 | 0 | 6 | 薄 |
| `app/providers/memory/sqlite_memory.py` | 0 | **0** | 1 | 2 | **健康时不可见** |
| `app/character/lifecycle.py` | 0 | **0** | 0 | 2 | **健康时不可见** |
| `app/runtime/presentation_capabilities.py` | 0 | **0** | 0 | 1 | **健康时不可见** |
| `app/runtime/management.py` | 0 | 15 | 7 | 1 | ✅ 有面包屑 |
| `app/avatar/{controller,state,permission}.py` | 1–3 | 4–7 | 0–3 | 0 | ✅ 有面包屑 |

**结论**：回复主链路（decision → tts → turn_stream → memory save）**在正常工作时完全不输出**。
所以 §18.1 的路由是**必要不充分** —— 要度量"离线闸门有没有产生差异"，必须先让**一轮对话可见**。

## 18.3 下一步（已排进目标）

1. **给一轮对话加一条紧凑面包屑**（每轮 1 行 INFO，含：本轮哪些闸门触发/跳过、注入了几条记忆、
   TTS 切了几句、耗时），把 pipeline 变成可观测的；
2. 然后才谈 §2 的离线闸门 A/B（低信息检测、摘要未变跳过、合并聚类、仲裁配对、洞察去重、主动抑制）——
   每个都要"开/关差异"的实测数字；
3. 无用者**有据才删**。

## 18.4 更正：主链路**并非不可观测** —— 早有一份按轮的结构化记录

**更正记录**：§18.2 由"`logger.<level>(` 计数为 0"推出"主链路在正常工作时完全不可见"，
**这个推论不完整、结论也应收回**。静音的只是**日志流**；运行时链路另有一份**按轮的结构化记录**，
而且一直在跑：

- 生产者：`app/runtime/turn_recorder.py`（`TurnRecorder`），
  **每轮调用点 `app/runtime/runtime.py:826-827`**；
- 落盘：`data/runtime/turns.db`（`turn_traces` 表，保留 500 轮；实测 500 行，
  最后写入 2026-09-11 13:42）；
- `detail_json` 每轮含：`input{text,inputMode,visual}`、`response{text,segments}`、
  `performance{emotion,leak,behavior,attention,intensity,energy,naturalVAD,contextTags,motionPlan}`、
  **`memory{retrieved,committed}`**、`prompt{view,contextBudget}`、`usage{tokens,model,cost,finish_reason}`、
  `visual{16 项}`、**`latency{e2eMs,textReadyMs,textStreamedMs,ttsFirstClipMs,llmFirstTokenMs,stepsMs}`**、
  **`timeline`（实测 15 个事件，带 offset/duration）**、`warnings`、`error`。

**所以步骤②的入口不是"先加日志"，而是"先读 turns.db"** —— 量的分母已经在那儿了。

### 实测（500 轮）

| 维度 | 数字 |
|---|---|
| 相位 | completed **257** / failed **243** |
| 来源 | user 291 / initiative 209 |
| 失败构成 | `INSUFFICIENT_BALANCE` **190**、`pipeline.DecisionStep` 21、`vision.provider_request_failed` 8、`UNAUTHORIZED` 6、`pipeline.ASRStep` 6（连不上 19201）、`UPSTREAM_RATE_LIMITED` 3、`vision.disabled_by_settings` 3、`asr.empty_transcript` 3 |
| 失败时间分布 | **最后一次失败 09-05 09:36；09-06 起全部 completed** → 是**历史事故期**（余额耗尽 + ASR/TTS 服务宕），非现存代码缺陷 |
| warnings | 108/500 轮；`assistant_reply_semantic_recovered` 53、`tsundere_leak_derived` 25、`tts.failed`（连不上 19203）18、`emotion_semantically_adapted` 20、`assistant_reply_sanitized` 3 |
| 延迟（仅 35 轮有 e2e） | p50 **12.3 s**、p90 **49.6 s**、max 261 s |
| 聚合步时 | text_ready 713 s、DecisionStep 689 s、tts_first_clip 669 s、TTSStep 173 s |
| 记忆 | retrieved 均值 **4.02/轮**（max 9；11 轮为 0）；committed 均值 0.01（提交几乎都在离线抽取里） |

### 由这份记录新增的一条线索（补 §17.1）

`emotion_semantically_adapted` 来自 **`app/runtime/response_interpreter.py:114`** ——
这是**另一条活着的情绪路径**（把 LLM 给的标签适配到角色支持集，实测 20 轮：
`shy->calm`、`shy->neutral` 各 10；另有 `emotion_not_supported:calm->neutral` 2 轮）。
它与 §17.1 的 `classify_emotion` **不是同一机制**：生产里的情绪 = LLM 判定 + 适配层，
这也再次解释了为什么第三档（关键词+原型）永远走不到。

**待办（步骤②）**：以 `turns.db` 为分母，对六个离线闸门做 A/B ——「这个闸门有没有产生可观测差异」。

---

# 19. 六个离线闸门的端到端实测：**三个有真实效果、两个零效果、一个被门槛堵死**

用真实语料（`data/memory/memory.db` 活跃行 + `logs` 全部转录）逐个量，
脚本 `.tmp/audit-eval/gate_effects.py` / `gate_effects2.py`。
每个闸门只回答一个问题：**它有没有产生可观测差异**。

活跃记忆：alice **26** / jingyu **33** / monika **41**。

| 闸门 | 位置 | 前提成立？ | 实测触发 | 可观测效果 |
|---|---|---|---|---|
| ① 低信息检测 | `extractor.py:104` | ✅ | monika **45/122 窗口（37%）**；alice/jingyu **0/18** | **省下 45 次抽取 LLM 调用**（真实效果） |
| ② 摘要未变跳过 | `extractor.py:237` / `:574` | ✅ | **0/10 真实连续摘要对**（逐字节相同也 0） | **零效果**（语料里摘要从不重复） |
| ③ 合并聚类 | `merger.py:53` / 门槛 `:171` | ❌ **2/3 角色不成立** | alice 26 行「够不到（差 14）」、jingyu 33「差 7」→ **整个 `merge_memories` 直接跳过**；monika 41 行可达，找到 **8 组（最大一组 9 条）** | **被门槛堵死**：alice/jingyu 明明各有 3/8 组候选却永不合并 |
| ④ 仲裁配对 | `arbitrator.py:72` | ✅ | 生产实测 **pairs=1~2/周期，proposed=0，confirmed=0**（历史 `Arbitration retired` 全量 0 次） | **零效果**：每周期花 1 次 propose LLM 调用，从未退休过任何记忆 |
| ⑤ 洞察去重 | `reflection.py:228` | ⚠️ 几乎无输入 | 洞察总数 alice 0 / jingyu 1 / monika 3；**近重复对 0** | **零效果**（不是坏了，是没有东西可去重） |
| ⑥ 主动抑制 | `initiative_memory.py:10`（`RECENT_DISCUSSION_COSINE=0.60`） | ✅ | 12 轮主动发起里 **3 轮（25%）** 会被抑制 | **真实效果**：挡掉 3 次"刚聊过又提起" |

## 19.1 三条要人拍板的结论

1. **③ 的 `_MIN_MEMORIES_TO_MERGE = 40`（`merger.py:34`）与真实语料规模不匹配**：
   三个角色是 26/33/41 行，**两个角色永远够不到门槛**，而它们的候选组是存在的（3 组 / 8 组）。
   → **2026-09-12 决定并实施：门槛降为 25，并做成 `MEMORY_MERGE_MIN_ROWS` 环境变量**
   （默认 25；设 `40` 即回滚，无需改代码）。依据：唯一可达的角色 monika 实测
   `considered=3 merged=2 obsolete=4` —— 把 3 条洞察 + 2 条关系风格 + 1 条偏好合并成 2 条**并集行**，
   信息零丢失（存活行 #292/#293 就是被退休行的并集）；成本上限 `_MAX_GROUPS=3` → ≤3 次 LLM 调用/角色/天。
   **生效时点**：合并跑在每日批次（`ticker.py:_on_daily`），所以**次日生效**，用新的
   `Memory merge for <char>: considered/merged/obsolete/skipped` 日志观察。
   新增测试 `test_merge_threshold_is_env_overridable`（这条测试顺带抓出 `merger.py` 缺 `import os` 的真 bug）。
2. **④ 是"有成本、无可观测收益"**：pairs 有 1~2，`proposed` 恒为 0。两种解释需要区分：
   (a) 大模型看过后认为没有过时项（**这是它该有的保守行为**，成本 = 每周期 1 次 LLM 调用）；
   (b) 提案被 `arbitrator.py:200-207` 的候选过滤掉了。
   现在的日志只能看到 `proposed=0`，**分不出这两种**。要定性得再补一条"原始回复长度/解析结果"的日志。
3. **② 与 ⑤ 的"零效果"性质不同**：② 是**有输入但从不命中**（摘要永不重复 → 可以问它还有没有必要）；
   ⑤ 是**没有输入**（洞察本来就少）→ 该先解决"洞察产出太少"，而不是动去重。

## 19.2 口径说明（不要过度解读）

- ① 的窗口是我按"每 20 轮切一段"重建的近似（生成侧的窗口来自 `store.summary_window`，
  以"上次摘要之后"为界）；**趋势可信，绝对数字是近似**。
- ⑥ 的抑制率用"主动发起内容的向量 vs 其前 12 条转录"复算，与 `initiative_memory` 的实际调用点
  （是否传入同一批 recent turns）可能有差异。
- ④ 的 1~2 pairs 是我用"最近 5 行当新行"复算的；生产中 `new_rows` 只含本轮真正写入的行，**通常会更少**。
- 本轮**未改任何 app/tests 代码**（只有 `.tmp` 探针 + 本文档），故无需重跑全量；
  当前代码仍对应 `993 passed / 0 failed`。
