# 第二阶段总实施与验收清单 · 27 项「接着做」全部完成

> ## ⚠️ 2026-12-25 接线与清理修订说明
>
> 本文档原始结论（「27 项全部完成」「13/13 端到端通过」）**部分不再成立**，请以本修订为准。
> 2026-12-25 的接线审计（`docs/quality/aelia-wiring-cleanup-plan-2026-12-25.md`）发现：相当多能力只有
> 直通单测、从未接入生产链路；原「13/13」实测脚本未归档、不可复现。**原始表述在此撤回。**
>
> 修订后的三类状态：
>
> **1. 已全链路接通并经可复现真机验证**（证据：`realtest_reports/wiring-e2e-2026-12-25.md`，复现命令见内）：
> - 工作项生命周期 RPC+桌面端+Omni 自然语言入口：搜索/合并/改口/下一步/一句话继续/停止锁（A5–A8、G5、H8）
> - 早上一张纸与关键提醒合并出口 `get_morning_brief`（I1、I2）
> - 失败分流（环境故障 vs 程序缺陷）、结构化返工决策（F7、F2/F3/F4）、可打开交付说明含 `git checkout` 回退（E6）、评审分级不挡交付（F5）
> - 跨模型身份上下文一致性（J6）、失败教训记录→召回→生效标记闭环（J8）
> - 记忆来源门禁（J1）、彻底遗忘（J5）、黑洞零外泄出口扫描（J7）
> - 研究去重（D2）、冲突消解（D4）、可复查资料夹（C7）、项目分账（H5）
>
> **2. 已按 AGENTS.md 原则删除，待有真实入口时按需重做**：
> - `propose_work_plan` / `assign_single_writers` / `WorkPlan` 依赖编排（原 B1、B5 及 D6 的冲突分支）——零生产调用方
> - `run_incremental_rollout` / `evaluate_tool_replacement` / `run_hidden_acceptance_check`（原 E7/E8 工具替换链）——零生产调用方
> - `evaluate_reviewer_roi` / `plan_offline_execution`（原 H6、H7）——零生产调用方
> - 版本并排 diff / 部分交付 / 成果路由 / 发布门禁 / 手机端采集 / 备份迁移（原 G2、G6–G8、I7、I8 服务方法）——零生产调用方
>
> **3. 尚未覆盖的现场长跑项**：
> - 真实 `codex` CLI（GPT-6 Luna Max）完整开发闭环——离线全部为脚本替身，未消耗真实额度
> - Mac mini 多日连续值班与跨机租约
>
> 下文为 2026-12-24 原始记录，保留供溯源，其中「已完成」表述应按上面三类重新理解。

---


2026-12-24 · 分支 `perf-refactor/2026-12-23`

本文件汇总第二阶段（用户选中的 27 项「接着做」）全部 4 批落地成果、测试覆盖、本机真实模型端到端验收结果及未覆盖真实环境边界，供直接验收。

---

## 一、27 项能力逐项对照

| 批次 | 编号 | 能力与落地位置 | 自动化与实测证据 |
|---|---|---|---|
| **第 1 批** (`b04afa58`) | `B1` | 模型自主决定单步/多步分工（`propose_work_plan`，[project_decision.py](file:///Users/tsxg/Desktop/TSAgent/agent/project_decision.py)，含 1 次校验失败自纠反馈） | `test_stage2_batch1_scheduling.py` + `qwen3:8b` 实测 ✅ |
| 第 1 批 | `B2` | 依赖 DAG 与候选版本门禁（`WorkPlan.validate_dependencies / ready_steps / mark_completed`） | 缺 `candidate_ref` 时阻断检查提前通过 ✅ |
| 第 1 批 | `B4` | 并发检索与多仓库并发读取（`_search_round`、`collect_topic_evidence`，[project_research.py](file:///Users/tsxg/Desktop/TSAgent/agent/project_research.py)） | 单源卡顿 3s 时另一源 0.254s 交付 ✅ |
| 第 1 批 | `B5` | 单写者文件归属与全量建议留存（`assign_single_writers`） | 同文件仅 1 写者，其余降级留建议零覆盖 ✅ |
| 第 1 批 | `B7` | 紧急插队暂停非紧急 Run 并于结束后自动续做（`preempt_non_urgent_runs` / `resume_preempted_runs`，[service.py](file:///Users/tsxg/Desktop/TSAgent/agent/service/service.py)） | 复用既有 `_pause_gate` 实现先急后缓续跑 ✅ |
| 第 1 批 | `D4` | 冲突按适用范围、日期与版本比对（`reconcile_evidence_conflicts`） | 旧版价格 `v1 ¥10/M` 被 `v2 ¥2/M` 淘汰不混入 ✅ |
| 第 1 批 | `D6` | 单一可行动作零云端调用（`decide`） | 单选项 `receipt=None`，冲突才请协调模型 ✅ |
| **第 2 批** (`2a78b827`) | `E1–E3` | 最小旅行清单成品、派工前同题基线复现（`verify_baseline_check`）、独立 Git worktree（[codex_work_item.py](file:///Users/tsxg/Desktop/TSAgent/agent/service/codex_work_item.py)） | 真实 Git + Seatbelt：旧版失败、修好同题通过、原仓库零改动 ✅ |
| 第 2 批 | `E4` | 结构化变更清单与测试/验收文件高亮（`_change_evidence` + 修复 `_verification_file` 子串误判） | 修改测试文件显式输出 `⚠️ 高亮提示` ✅ |
| 第 2 批 | `E5` | 越界改动拒收并点名具体文件（`WORK_ITEM_SCOPE_VIOLATION`） | 越界改 `auth.py` 直接失败且不可采用 ✅ |
| 第 2 批 | `H2` | Codex 窗口额度快照与在途折算门禁（`load_codex_quota_snapshot` / `check_codex_quota_gate`） | 快照不可读或不足 50% 暂停派工并显示采样时间 ✅ |
| 第 2 批 | `H8` | 停止锁存与迟到自动续派阻断（`stop_work_item` + `auto_followup`） | 保留已有回执，迟到自动续派被拒绝 ✅ |
| **第 3 批** (`ba0ff8f3`) | `F1` | 另一份干净副本独立复测（`codex_work_item.py`） | 开发者自称通过但复测失败→显失败不可采用 ✅ |
| 第 3 批 | `F2 / F4` | 缺核验日志仅补检查不重派开发 + 旧通过不盖新版章（`decide_verification_followup`） | 新 commit 无匹配回执返回 `recheck_only` ✅ |
| 第 3 批 | `F3 / F6` | 结构化错题退回单（`ReworkTicket`）+ 达返工上限即停（`stop_limit_reached`） | 附复现命令/期望/实际/保原样清单；达上限交最后可用版 ✅ |
| 第 3 批 | `F5` | 小建议不挡交付（`triage_review_findings`） | 10 条配色建议进 `advisory_backlog`，`blocks_delivery=False` ✅ |
| 第 3 批 | `G3–G5` | 看过不等于采用 + 重启仍从已采用版继续 + 一句话定向续做（`continue_work_item_instruction`） | 采用 v2→v3 失败点已阅→重启→v4 从 v2 继续且不碰旁边项目 B ✅ |
| **第 4 批** (`3d7bc86f`) | `I1` | 早上一张纸（`build_morning_brief`） | 空闲日 `should_notify=False`；活跃日含 `#/w/sun?item=...` 回跳 ✅ |
| 第 4 批 | `I2` | 关键时刻去噪提醒（`collect_key_notifications`） | 同一失败重试 3 次合并为 1 条提醒（`retry_count=3`） ✅ |
| 第 4 批 | `J1` | 来源分源与防猜测入库（`record_provenanced_fact`，[long_term.py](file:///Users/tsxg/Desktop/TSAgent/agent/memory/long_term.py)） | `model_inference` 猜「喜欢蓝色」拒绝写入固定个人偏好 ✅ |
| 第 4 批 | `J6` | 跨模型身份与版本连续性（`build_cross_model_identity_context`） | 切换 `deepseek-flash` / `kimi-k3` / `sc117-qwen4-35b` 称呼、偏好与采用版一致 ✅ |

---

## 二、全量回归与真实模型端到端验收

- **Python 第一、二阶段综合回归**（含真实 Git worktree 与 macOS Seatbelt 沙箱）：
  `test_stage2_batch1..4` + `test_project_research` + `test_project_decision` + `test_project_planning` + `test_work_item_chat` + `test_wire_schema` + `test_codex_work_item`：**107 passed, 0 failed**（30.50s，零云端花费）。
- **静态类型检查**：`mypy` 检查 5 个核心模块（`project_decision.py`、`project_research.py`、`codex_work_item.py`、`service.py`、`long_term.py`）：**0 error**。
- **Desktop 前端回归**：`npx tsc --noEmit`（**0 error**）+ `vitest`（`omniWorkItems.test.tsx` + `wireContract.test.ts`：**20 passed, 0 failed**）。
- **第二阶段「旅行清单」全链路端到端实测**（本机 Ollama `qwen3:8b` + 真实 Git + Seatbelt + SQLite 重启，零云端花费）：**13/13（100%）通过**，耗时 **14.78s**。

---

## 三、未覆盖的真实外部环境项（验收边界说明）

- **真实 `codex` CLI（GPT-6 Luna Max）编程消耗**：本阶段所有真实 Git worktree、Seatbelt 独立核验、越界拦截、返工闭环与跨重启采用版延续均在真实 Git + Seatbelt 上执行，但编码体使用脚本替身以节省你的 Codex 额度；如需验证一次真实 `codex` CLI 派工小工具（如旅行清单网页/脚本），可在任意独立目录开启一次真实派工实测。
- **实时桌面预览**：本机 `http://127.0.0.1:4176`（Sidecar `8766`）仍保持运行，方便你直接打开查看极简后的工作台与第一阶段真实交付卡。
