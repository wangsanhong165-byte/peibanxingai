# 项目 Agent 规则

## 单模型委派（质量优先）

本项目允许主 Agent（我，不是 Codex）使用 `.agents/skills/delegate-pi/SKILL.md`，把边界明确、可验证、且经用户批准的机械执行任务同步委派给 Pi CLI。

固定调用链：

```text
主 Agent -> Pi CLI -> OpenCode Go -> DeepSeek V4 Flash
```

- 唯一 provider：`opencode-go`
- 唯一模型：`deepseek-v4-flash`
- 唯一推理档位：`thinking=max`，禁止任何降档；省 token 不得以降低推理强度为代价
- 禁止其他执行 CLI、其他模型、自动模型选择、fallback 和并行修改同一批文件
- 默认不委派：只有主 Agent 向用户列明任务边界并获用户同意后，才可委派

主 Agent 负责需求、调查、规划、架构、人格系统核心、任务拆分、高风险修改、安全敏感修改、最终 Review、最终测试、最终验收和视觉生成。Pi 只负责已经拆清边界、可自动验证的机械实现、局部修复、测试补充、lint、类型、文档同步、重复性修改和指定模块调查；人格系统核心、认知模块、架构和高风险改动永远不委派。

调用 Pi 后，主 Agent 必须检查完整输出与 Git diff，逐文件 Review，并独立运行测试。Pi 的完成声明不是验收证据；不合格结果由主 Agent 修复或拒绝。

临时禁用委派：把 `.agent-router/config.json` 中的 `enabled` 改为 `false`。

## 验证纪律（必须遵守）

1. 任何结论/断言必须有 `file:line` 证据；没读过该文件就不得下结论，禁止凭印象发言。
2. 报告与反驳不得夸大证据；被问及时必须给出与先前核实一致的结论，发现前后矛盾立即认账修正。
3. 修改任何文件前，先列出改动面清单（文件/行/连带调用方/连带测试）等确认后再动手。
4. 动代码前跑相关测试，动完再跑一遍；完成声明不算验收证据。
5. 拿不准的、有歧义的，先问，不猜不赌；涉及删除/迁移先扫全仓库引用。

## 根目录纪律（2026-09-13 清理后新增）

用户明确要求管住根目录（"太乱了各种文件夹"）。清理时实测：根目录 37 个条目、非源码占用约 **4.6 GB**，
而 `.gitignore` 其实**早已覆盖**它们（`.tmp/`、`.tmp_*/`、`.pytest-*/`、`.uv_cache/`、`_cache/`、
`_runs/`、`tmp/`、`logs/`、`models/`）——所以这不是"污染仓库"，是**占硬盘 + 目录列表噪音**。

规则：

1. **一切临时产物只放 `.tmp/`**（已 ignore），或放系统临时目录；**不得在根目录新建目录或脚本**。
   pytest 用 `--basetemp=.tmp/<固定名>`（固定名会被 pytest 每次清空 ⇒ 稳态一份，别用递增命名，
   我一次会话手敲 `bt-rNN` 就造了 142 个目录 / 1.6 GB）。
2. **根目录只留**：源码目录（app/config/contracts/data/docs/electron/frontend/scripts/tests/tools/
   backgrounds）、模型（models/）、以及仓库入口文件（run.py、soulctl.*、requirements*、pytest.ini、
   README/AGENTS/ARCHITECTURE/THIRD_PARTY_NOTICES、.gitignore、skills-lock.json）。
3. **不得删除别人的临时区**（`.tmp_neuro/`、`.tmp_live2d_eval/`、`.tmp_video/`、`_runs/`、`tmp/`
   属其他并行工作线）；要删先问。
4. **别把工具链目录提交**（`.uv_cache/` ≈1 GB 包缓存、`frontend/node_modules/`）；它们已 ignore。
5. 自查命令：`git status --short` 看仓库级脏物；`Get-ChildItem -Force` 数根目录条目；
   >20 个目录或根目录出现新脚本时，先归位再干活。


