# 第二阶段 · 第 1 批实施与验收 · B1、B2、B4、B5、B7、D4、D6 调度、并发与分歧决策

2026-12-24 · 分支 `perf-refactor/2026-12-23`

本批落地第二阶段第 1 批（7 项「接着做」能力），复用现有 `agent/project_decision.py`、`agent/project_research.py` 与 `agent/service/service.py` 暂停/恢复机制，未新增多余模块，严格遵循 `AGENTS.md`（LLM 负责分工决策、Harness 负责机械边界与状态不变量）。

---

## 一、本批完成内容

1. **B1 模型自主决定是否分工（`propose_work_plan`）**：
   - 在 [project_decision.py](file:///Users/tsxg/Desktop/TSAgent/agent/project_decision.py) 新增 `WorkStep`、`WorkPlan` 与 `propose_work_plan()`，由本地千问模型直接判断 `single_step`（如单纯查资料）与 `multi_step`（如做成工具：调研/开发/独立检查），不用关键词硬编码。
2. **B2 依赖顺序与候选版本门禁（`WorkPlan.validate_dependencies` / `ready_steps` / `mark_completed`）**：
   - 机械校验 DAG 无环、无悬空依赖；当计划含 `prototype` 与 `verify` 时，强制 `verify` 必须依赖 `prototype`。
   - 上游 `prototype` 未产出非空 `candidate_ref` 时，`ready_steps()` 不释放 `verify`，强行调用 `mark_completed()` 报错阻断（`候选版本尚未产出，检查不能提前报通过`）。
3. **B4 互不影响的检索/抓取并发执行（`agent/project_research.py`）**：
   - 将 `_search_round()` 中多个 `(query, source)`（GitHub / Tavily / DuckDuckGo）与 `collect_topic_evidence()` 中多仓库文档拉取改造为 `asyncio.gather(..., return_exceptions=True)`，并为单源增加有界超时 `source_timeout_s`。
   - 某个来源卡住或超时时，其余并发来源仍按时交付结果，卡住来源仅在 `attempts` 中记录错误。
4. **B5 单写者文件归属与建议留存（`assign_single_writers`）**：
   - 在 [project_decision.py](file:///Users/tsxg/Desktop/TSAgent/agent/project_decision.py) 新增 `FileAssignment`、`FileOwnershipPlan` 与 `assign_single_writers()`：规范化相对路径，每个文件只允许首位 `writer` 独占写入，后续对同一文件的写请求自动降级为 `reviewer_demoted` 并保留其修改意见，所有 `reviewer` 建议完整留存、文件零覆盖。
5. **B7 紧急插队暂停与结束后自动续做（`agent/service/service.py`）**：
   - 复用现有 `pause_run` / `resume_run` 协作式 `_pause_gate`，新增 `preempt_non_urgent_runs()` 与 `resume_preempted_runs()`，并在 `_run_start()` 中接入 `metadata["urgent"] = True`：紧急任务启动时暂停同用户非紧急运行中任务，紧急任务完成后自动恢复被暂停任务。
6. **D4 冲突按适用范围、日期与版本比对（`reconcile_evidence_conflicts`）**：
   - 在 [project_research.py](file:///Users/tsxg/Desktop/TSAgent/agent/project_research.py) 新增 `EvidenceClaim`、`ConflictResolution` 与 `reconcile_evidence_conflicts()`：不同适用范围按范围并列保留（`scope_partitioned`）；同范围不同取值按 `(effective_date, version)` 淘汰旧版（`resolved_by_recency`），确保旧价格不混入新版算例；同范围且日期/版本平手保留为 `unresolved` 交由 D6 处理。
7. **D6 单一可行动作零云端调用（`agent/project_decision.py`）**：
   - 复验并锁定 `decide()` 现有路径：仅 1 个合法动作时由 `mechanical()` 决策且零云端调用（`receipt is None`）；存在合法分歧（如 `conflict -> ["investigate", "clarify"]`）时才调用协调模型。

---

## 二、离线回归与静态检查

- `pytest -q tests/test_stage2_batch1_scheduling.py tests/test_project_decision.py tests/test_project_research.py tests/test_v23c_agent_service.py`：**57 passed, 0 failed**（3.04s）
- `mypy agent/project_decision.py agent/project_research.py agent/service/service.py`：**0 error**

---

## 三、真实模型实测（本机 Ollama `qwen3:8b`，零云端花费）

隔离临时目录运行 `verify_stage2_batch1_live.py`：

| 验收项 | 实测结果 | 结论 |
|---|---|---|
| B1 模型自主分工 | 「找资料了解旅行清单」→ `single_step: [research]`；「做成旅行清单小工具并写独立检查」→ `multi_step: [s1:prototype, s2:verify(depends_on=s1)]` | ✅ |
| B2 候选门禁 | `prototype` 产出 `candidate_ref` 前 `verify` 被阻断；产出后放行通过 | ✅ |
| B4 并发抗卡顿 | DuckDuckGo 模拟卡顿 3.0s（`source_timeout_s=0.25`），GitHub 在 **0.254s** 内正常交付仓库结果 | ✅ |
| B5 单写者留建议 | 两写者 + 一审查者指向 `src/app.tsx`，仅 `luna-1` 独占写入，3 条建议全部留存 | ✅ |
| B7 紧急插队续做 | 紧急 Run 自动暂停非紧急 Run，紧急 Run 先完成，原 Run 随后恢复并完成 | ✅ |
| D4 旧版价格不混入 | `2025-01 v1 ¥10/M` 被 `2026-12 v2 ¥2/M` 淘汰出活跃清单 | ✅ |
| D6 单选零云端 | 唯一合法动作 `deliver` 走本地规则，`receipt = None` | ✅ |

- **完成率：7/7（100%），耗时 19.52s**。
- **未覆盖项**：本批尚未把 `B1/B2/B7` 接到实际多轮编码执行器（Luna Max + 独立 worktree），将在紧接着的 **第二阶段 · 第 2 批（E1–E5, H2, H8）** 中接入真实 Git worktree 与编程执行链路。
