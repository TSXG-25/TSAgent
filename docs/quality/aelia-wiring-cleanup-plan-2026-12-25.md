# TSAgent 接线整改与死代码清理实施方案（供编程模型逐步执行）

- **制定日期**：2026-12-25
- **适用分支与基线**：`perf-refactor/2026-12-23` @ `6bef0bb31`
- **目标**：彻底解决评审指出的两类核心问题——① 二/三阶段大量代码为“孤立函数 + 直通单测、运行时零调用”；② 真机端到端 7/7 声明不可复现且未经过活路径——让保留的每一项能力都从真实入口（Wire RPC / 桌面端 / Omni 对话 / 后台执行主循环）端到端生效，并删除无真实消费者的死模块。

---

## 0. 执行前必须遵守的硬性约束

1. **严格遵守 [AGENTS.md](file:///Users/tsxg/Desktop/TSAgent/AGENTS.md)**：
   - 优先删除冗余与无消费者模块，**不保留生产零引用的孤立文件或函数**；
   - 单一权威路径，不写兼容层、不加猜测性防御分支、不吞异常；
   - 离线测试禁止调用 DeepSeek 真实 API，统一屏蔽云端 key 并强制本地 Ollama：
     ```sh
     OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= TSAGENT_LLM_PROVIDER=ollama python -m pytest -q
     ```
2. **保持桌面端极简风格**：
   - 不新增星球工作台，不重新启用游戏试玩，不在事项页面堆砌复杂管理面板；
   - 新增 UI 入口只放最少最关键的控件（见 Step 1.5）。
3. **完工定义（Definition of Done，全部满足才允许宣称完成）**：
   - 新增的静态可达性测试 `tests/test_no_dead_wiring.py` 通过：**保留的二/三阶段公共方法与领域函数在生产代码中 0 孤立**；
   - `agent/aesthetic.py`、`agent/duty.py` 等无真实调用方的孤岛已彻底删除；
   - Python 离线回归 + `mypy` + Desktop `tsc --noEmit` + Vitest 全部 0 报错；
   - 仓库内落盘可复现真机端到端评测脚本 `scripts/eval/verify_live_wiring_e2e.py`，实际使用本机 Ollama 运行并将原始结果归档至 `realtest_reports/`；
   - 修正 `docs/quality/aelia-stage2-summary-2026-12-24.md` 与 `docs/quality/aelia-stage3-summary-2026-12-24.md` 中不实的「88/88」与「7/7」宣称。

---

## 1. 全量处置清单（接线 vs 删除，禁止自由发挥）

下表涵盖 `ba457bd5..6bef0bb31` 引入的全部未接线符号，编程模型按表逐项处理，不得遗漏或私自保留死代码：

| 文件 | 符号 / 行号 | 处置 | 目标活路径 |
|---|---|---|---|
| `agent/aesthetic.py` | 全文件（L1–L319，K1–K8） | **删除** | 无前端交互与运行时入口；同步删除 `tests/test_stage3_batch5_aesthetics.py` |
| `agent/duty.py` | 全文件（L1–L140，I3–I6） | **删除** | 未接入调度循环且无双机实跑入口；待 Mac mini 真实值班立项时直接接入 `_scheduler_loop` |
| `agent/service/service.py` | `work_item_next_action` (L1080), `search_work_items` (L1122), `revise_work_item_goal` (L1151), `merge_work_items` (L1189), `continue_work_item_instruction` (L1584), `stop_work_item` (L1615) | **保留并全链路接线** | Step 1：`contracts.py` → `local_protocol.py` → `wire_schema.py` → `wire.generated.ts` → 桌面端 + Omni 对话 |
| `agent/service/service.py` | `build_morning_brief` (L1410), `collect_key_notifications` (L1501) | **保留并全链路接线** | Step 1：合并暴露为只读 RPC `get_morning_brief`，桌面端顶部极简折叠条消费 |
| `agent/service/service.py` | `build_cross_model_identity_context` (L1372) | **保留并接线** | Step 3：接入 `codex_work_item._managed_assignment` 与 `project_planning.make_plan` 上下文 |
| `agent/service/service.py` | `compare_candidate_versions` (L1229), `deliver_partial_result` (L1246), `route_artifact_to_workbench` (L1262), `build_publish_checklist` (L1283), `mobile_capture_idea` (L1295), `export_state_backup` (L1317), `restore_state_backup` (L1357) | **删除** | 当前无真实 RPC/CLI/移动端消费者，不留孤立方法 |
| `agent/project_decision.py` | `triage_review_findings` (L344), `ReworkTicket` (L363), `VerificationFollowup` (L388), `decide_verification_followup` (L399) | **保留并接线** | Step 3：接入 `codex_work_item.py` 核验失败与评审分流活路径 |
| `agent/project_decision.py` | `WorkStep` (L114), `WorkPlan` (L126), `propose_work_plan` (L227), `FileAssignment` / `FileOwnershipPlan` / `assign_single_writers` (L276–330), `PlanAdjustment` / `prune_work_plan_step` (L483–535), `TemplateStep` / `ReusableProcessTemplate` / `extract_process_template` / `instantiate_process_template` (L538–593) | **删除** | 当前无多步调度器消费 `WorkPlan`，按 AGENTS.md 第 7 条先删 |
| `agent/project_research.py` | `deduplicate_evidence_facts` (L2159), `reconcile_evidence_conflicts` (L1977), `save_research_dossier` (L2056), `load_research_dossier` (L2107) | **保留并接线** | Step 2：接入 `collaborative_research()` 主流程与 `WorkItemChat.research()` 落盘 |
| `agent/project_research.py` | `diff_tracked_project_updates` (L2112), `MinorityOption` / `retrieve_minority_options` (L2182–2203), `SourceAnchor` / `ConclusionLink` / `rephrase_conclusion` (L2206–2231) | **删除** | 当前无追踪定时任务或重写入口调用 |
| `agent/service/codex_work_item.py` | `classify_failure_origin` (L902), `OpenableReleaseNote` / `build_openable_release_note` (L788–822) | **保留并接线** | Step 3：接入 `execute_work_item()` 失败分流与通过交付摘要 |
| `agent/service/codex_work_item.py` | `run_incremental_rollout` (L825), `ToolBenchmarkRun` / `evaluate_tool_replacement` (L848–886), `run_hidden_acceptance_check` (L927) | **删除** | 当前无灰度编排器、工具基准库与隐藏用例注册表 |
| `agent/flash_budget.py` | `record_work_item_cost` (L254), `work_item_cost_summary` (L282) | **保留并接线** | Step 2：接入 `WorkItemChat.research()` 结账与 `service.get_work_item()` 交付卡费用汇总 |
| `agent/flash_budget.py` | `evaluate_reviewer_roi` (L310), `plan_offline_execution` (L332) | **删除** | 当前无 ROI 策略自动裁剪入口与离线编排器 |
| `agent/memory/long_term.py` | `record_provenanced_fact` (L196), `forget_fact_completely` (L585), `enforce_blackhole_isolation` (L606), `record_failure_lesson` (L616), `recall_failure_lessons` (L634), `mark_lesson_applied` (L660) | **保留并接线** | Step 4：分别接入 `memory/persistence.py`、`service.forget_fact`、`service.build_morning_brief` / `project_cloud.py`、`codex_work_item.py` |
| `agent/memory/long_term.py` | `record_memorable_moment` (L469), `project_scope` (L494), `update_scoped_preference` (L501), `get_fact_history` (L549), `get_scoped_preferences` (L567) | **删除** | 当前 `MemoryService` 尚未切到项目级 scope，保留会形成双轨写入 |

> **说明**：已经在活路径上的代码保持不动——包括第一阶段全部 18 项、`preempt_non_urgent_runs` / `resume_preempted_runs`（`service.py`）、`load_codex_quota_snapshot` / `check_codex_quota_gate` / `verify_baseline_check` / `_change_evidence` 高亮与 `_verification_file` 修复（`codex_work_item.py`）、`_resolve_work_item_redirect`（`service.py`）、并发搜索 `_run_github/_run_tavily/_run_ddg` 与 Mini 35B `enable_thinking: False` 修复（`project_research.py`）。

---

## 2. 分步实施步骤（每步独立开发、独立验证、独立提交）

### Step 1：打通工作项核心生命周期与晨报（Wire RPC + 桌面端 + Omni 对话）

**目标**：让 `stop_work_item`、`continue_work_item_instruction`、`search_work_items`、`merge_work_items`、`work_item_next_action`、`revise_work_item_goal`、`get_morning_brief` 成为真实的 JSON-RPC 方法，并在极简桌面端和 Omni 自然语言对话里真实可用。

#### 1.1 规范 DTO 契约（`agent/service/contracts.py`）
在 `agent/service/contracts.py` 的 WorkItem DTO 区域新增以下 `@dataclass(frozen=True)` 请求/响应类型（参照现有 `UpdateWorkItemRequest`、`WorkItemLookupRequest`、`WorkItemSummary` 写法，自带 `from_dict` / `to_dict` 或沿用现有 `contracts.py` 序列化约定）：
1. `SearchWorkItemsRequest(tenant_id, user_id, request_id, query: str, limit: int = 50)`
2. `MergeWorkItemsRequest(tenant_id, user_id, request_id, primary_task_id: str, duplicate_task_id: str)`
3. `MergeWorkItemsResult(primary_task_id: str, merged_task_id: str, item: WorkItemSummary)`
4. `ReviseWorkItemGoalRequest(tenant_id, user_id, request_id, task_id: str, new_goal: str, revision_note: str = "", cancelled_steps: tuple[str, ...] = ())`
5. `ContinueWorkItemRequest(tenant_id, user_id, request_id, task_id: str, instruction: str, approved_model: str = "")`
6. `StopWorkItemResult(task_id: str, stopped: bool, cancelled_run_ids: tuple[str, ...])`
7. `WorkItemNextActionResult(task_id: str, status: str, next_action: str, waiting_decision: bool, options: tuple[str, ...])`
8. `MorningBriefRequest(tenant_id, user_id, request_id, since_hours: int = 24)`
9. `MorningBriefResult(generated_at: str, summary: str, completed_count: int, failed_count: int, pending_decisions: tuple[dict[str, Any], ...], notifications: tuple[dict[str, Any], ...])`

#### 1.2 统一 `agent/service/service.py` 对应方法的入参/出参为上述 DTO
- 修改以下 7 个方法签名，使其直接接收上述 Request DTO、返回上述 Result DTO（因为 `SidecarDispatcher._forward` 会统一调用 `spec.params.from_dict(params)` 再传给 `service.<method>(request)`）：
  - `search_work_items(self, request: SearchWorkItemsRequest) -> list[WorkItemSummary]`
  - `merge_work_items(self, request: MergeWorkItemsRequest) -> MergeWorkItemsResult`
  - `revise_work_item_goal(self, request: ReviseWorkItemGoalRequest) -> WorkItemSummary`
  - `work_item_next_action(self, request: WorkItemLookupRequest) -> WorkItemNextActionResult`
  - `continue_work_item_instruction(self, request: ContinueWorkItemRequest) -> RunHandle`
  - `stop_work_item(self, request: WorkItemLookupRequest) -> StopWorkItemResult`
  - 新增 `get_morning_brief(self, request: MorningBriefRequest) -> MorningBriefResult`：内部直接整合调用 `self.build_morning_brief(...)` 与 `self.collect_key_notifications(...)`（同时把 `build_morning_brief` 和 `collect_key_notifications` 收口为私有辅助 `_build_morning_brief` / `_collect_key_notifications`，避免重复公共入口）。

#### 1.3 注册传输方法并生成 TypeScript 契约
1. 在 `agent/service/local_protocol.py` 的 `LocalTransportMethod` 枚举中添加：
   - `SEARCH_WORK_ITEMS = "search_work_items"`
   - `MERGE_WORK_ITEMS = "merge_work_items"`
   - `REVISE_WORK_ITEM_GOAL = "revise_work_item_goal"`
   - `WORK_ITEM_NEXT_ACTION = "work_item_next_action"`
   - `CONTINUE_WORK_ITEM = "continue_work_item"`
   - `STOP_WORK_ITEM = "stop_work_item"`
   - `GET_MORNING_BRIEF = "get_morning_brief"`
2. 在 `agent/service/wire_schema.py` 的 `WIRE_METHODS` 映射中使用 `_plain(...)` 注册上述 7 个方法（`SidecarDispatcher` 会自动转发，**无需改 `dispatcher.py`**）。
3. 运行代码生成脚本更新 `apps/desktop/src/service/wire.generated.ts`：
   ```sh
   PYTHONPATH=.venv/lib/python3.12/site-packages python3 scripts/gen_wire_types.py
   ```
4. 更新 `tests/test_wire_schema.py` 和 `tests/test_desktop_local_protocol.py`（如断言方法总数或契约覆盖）。

#### 1.4 接入前端服务层（TypeScript）
更新以下 3 个文件，新增 7 个方法及类型定义：
- `apps/desktop/src/types/service.ts`（声明 TS 接口与返回类型）
- `apps/desktop/src/service/localAgentServiceClient.ts`（调用 `this.call("search_work_items", ...)` 等 7 个 RPC）
- `apps/desktop/src/service/mockAgentService.ts`（补齐对应 mock 实现，避免 `tsc` 与 Vitest 报错）

#### 1.5 极简桌面端 UI 接入（`apps/desktop/src/workspaces/sun/WorkItems.tsx` & `apps/desktop/src/app/i18n.ts`）
严格保持极简，仅新增 4 个克制入口：
1. **顶部极简晨报一行折叠条**（`WorkItemList` 最上方）：调用 `service.getMorningBrief()`，有待决事项或通知时显示 1 行折叠 `<details>`（显示摘要数与展开列表），无新事项时不占版面；
2. **列表搜索框 + 合并操作**（`WorkItemList`）：
   - 在列表上方加 1 个单行 `<input type="search">`，输入非空时调用 `service.searchWorkItems({ query })`；
   - 在已展开项或合并模式下提供轻量「合并到另一事项」选择并调用 `service.mergeWorkItems(...)`；
3. **运行中「停止」按钮**（`WorkItemPage`）：当 `isRunning` 为真时，在波动渐变运行标志旁放 1 个紧凑按钮调用 `service.stopWorkItem({ taskId })`；
4. **交付卡内「一句话继续」输入框**（`DeliveryCard` 展开区底部，及 `WorkItemPage`）：当任务已确认范围/已有交付时，提供 1 行输入 + 提交按钮调用 `service.continueWorkItem({ taskId, instruction })`；并在标题旁显示 `workItemNextAction` 的一行简短提示。

#### 1.6 接入 Omni 自然语言对话路径
- 修改 `agent/cognition/intent_engine.py`（L374–425）：在 `work_item_action` 说明中增加 `"stop"`、`"search"`（让模型按自然语言判断，**严禁写关键词 if/else 硬编码**）；
- 修改 `agent/service/service.py`（L229）：把 `self.stop_work_item` 与 `self.search_work_items` 回调挂到 `context.work_item_chat`；
- 修改 `agent/work_item_chat.py`：
  - `action == "stop"`（或原 `"pause"` 对正在运行的 work item）真正调用 `stop_work_item`；
  - `action == "search"` 调用 `search_work_items` 并返回可点击事项链接列表。

#### Step 1 验收命令
```sh
OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= TSAGENT_LLM_PROVIDER=ollama \
  PYTHONPATH=.venv/lib/python3.12/site-packages python3 -m pytest -q \
  tests/test_wire_schema.py tests/test_desktop_local_protocol.py tests/test_work_items.py tests/test_stage2_batch2_coding.py tests/test_stage2_batch3_rework.py tests/test_stage2_batch4_duty_memory.py tests/test_stage3_batch1_lifecycle.py
cd apps/desktop && npx tsc --noEmit && npx vitest run src/service/wireContract.test.ts src/workspaces/sun/omniWorkItems.test.tsx
```

---

### Step 2：把研究去重、冲突消解、资料夹落盘与项目分账接进研究活路径

**目标**：让用户从 Omni 或桌面端触发一次真实协作研究时，自动经过去重、冲突消解、资料夹落盘与分项目计账，而不是只在单测里调函数。

#### 2.1 修改 `agent/project_research.py`
1. 在 `collaborative_research()`（约 L1685–1700，遍历 `packet.facts` 合并入 `all_facts` 时）：
   - 将当前收集到的事实列表过一遍 `deduplicate_evidence_facts()`，保留原件优先的去重结果，并把去重掉的转载计数记入 `all_notes`（有去重才记，无去重不刷屏）。
2. 在 `collaborative_research()` 审查完成、生成 `accepted_facts` 后（约 L1745–1770）：
   - 若存在针对同一主题/声明的多条证据，调用 `reconcile_evidence_conflicts()`；将产生的冲突消解说明（含来源版本/时效差异）追加到 `all_notes`，供 `render_collaborative_report(draft)` 自动呈现。
3. 清理本文件无调用方的函数：`diff_tracked_project_updates`、`MinorityOption`、`retrieve_minority_options`、`SourceAnchor`、`ConclusionLink`、`rephrase_conclusion`。

#### 2.2 修改 `agent/work_item_chat.py` 与 `agent/service/service.py`
1. 在 `WorkItemChat.research()`（L58–80）：
   - `collaborative_research()` 返回 `draft` 后，立刻调用 `save_research_dossier(draft, dossier_path)`，路径放在 `Path(self.store.path).resolve().parent / "research-dossiers" / f"{item.task_id}.json"`；
   - 将 `dossier_path` 写入 `project.research` 事件 `payload`；
   - 若本次研究存在模型花费或搜索调用，调用 `flash_budget.record_work_item_cost(item.task_id, model_micro_cny=draft.total_cost_micro_cny, search_credits=search_count)`。
2. 在 `agent/service/service.py` 的 `get_work_item()` 构建 `WorkItemDelivery` 时：
   - 若项目账本已有记录，通过 `flash_budget.work_item_cost_summary(task_id)` 校核/补齐累计模型花费；
   - `load_research_dossier()` 用于读取历史资料夹（例如复查或恢复展示）。
3. 清理 `agent/flash_budget.py` 中无调用方的 `evaluate_reviewer_roi` 和 `plan_offline_execution`。

#### Step 2 验收要求与命令
- 在 `tests/test_project_research.py` 新增活路径测试：直接调用 `WorkItemChat.research(...)`（stub LLM 与搜索返回含重复引文与冲突事实的响应），断言：
  1. 最终 `accepted_facts` 已去重且保留原件 URL；
  2. `research-dossiers/<task_id>.json` 文件在磁盘真实存在且可被 `load_research_dossier()` 读回；
  3. `flash_budget.work_item_cost_summary(task_id)` 返回非零费用记录。
```sh
OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= TSAGENT_LLM_PROVIDER=ollama \
  PYTHONPATH=.venv/lib/python3.12/site-packages python3 -m pytest -q tests/test_project_research.py
```

---

### Step 3：把环境故障分流、返工决策、发布说明与跨模型身份接进编程执行活路径

**目标**：让 `codex_work_item.py` 和 `project_planning.py` 在真实派工、核验失败、核验通过与评审环节自动执行这些能力。

#### 3.1 修改 `agent/service/codex_work_item.py`
1. **失败分流与返工决策**（在 `execute_work_item()` 约 L745–772，`not passed` 分支）：
   - 先调用 `origin = classify_failure_origin(exit_code=receipt.exit_code, output=output)`：
     - 若 `not origin["send_to_programmer"]`（网络/超时/缺失依赖等环境故障）：在 `payload` 设置 `failure_class = "environment"`、`failure_origin = origin`，并在 `summary` 写明「属于环境故障，不向开发者派发返工」；
     - 否则调用 `decide_verification_followup(...)`（传入当前 `candidate_commit`、已有返工次数、核验输出、允许路径），将结果存入 `payload["followup"]` 与 `work_item_progress`，并在 `summary` 输出明确的返工范围或停机问用户原因。
2. **通过时生成可打开交付与撤回说明**（`execute_work_item()` 的 `passed=True` 分支）：
   - 调用 `note = build_openable_release_note(candidate_commit=receipt.candidate_commit, base_commit=receipt.base_commit, open_command=receipt.command, sample_data="")`，将 `note.render_markdown()` 拼入交付 `summary`（包含 `git checkout` 回退说明）。
3. **评审结论分级**（`_trial_attempt()` L681–711，或评审汇总处）：
   - 将产生的 `reviews` 经 `triage_review_findings()` 分级为 `must_fix / optional_improvement / accepted_as_is`，写入 `progress["triage"]`。
4. **清理本文件无调用方函数**：删除 `run_incremental_rollout`、`ToolBenchmarkRun`、`evaluate_tool_replacement`、`run_hidden_acceptance_check`。
5. **清理 `agent/project_decision.py` 无调用方函数**：删除 `WorkStep`、`WorkPlan`、`_WorkSplitDraft`、`propose_work_plan`、`FileAssignment`、`FileOwnershipPlan`、`assign_single_writers`、`PlanAdjustment`、`prune_work_plan_step`、`TemplateStep`、`ReusableProcessTemplate`、`extract_process_template`、`instantiate_process_template`（保留 `decide`、`triage_review_findings`、`ReworkTicket`、`VerificationFollowup`、`decide_verification_followup`）。

#### 3.2 接入跨模型身份与约束上下文（J6）
- 在 `agent/service/service.py` 的 `start_work_item()`（创建 `CodexWorkItemAttempt` 处）调用 `self.build_cross_model_identity_context(tenant_id=..., user_id=...)`（可转为内部私有方法），将简短的跨模型身份/风格边界摘要附加进 `attempt.instruction` 或 `context_factory.py` 的共享指令中；
- 同步在 `agent/project_planning.py` 的 `make_plan()` 传入同一身份约束，确保千问 / Flash / Codex 看到一致的「霄」身份和用户边界，且不泄露私密或黑洞信息。

#### Step 3 验收要求与命令
- 保留并用**真实 `execute_work_item()` + 真实 Git worktree + macOS Seatbelt** 跑通集成测试：
  1. 核验命令打印 `ConnectError: offline` 退出码 1 → 断言 `payload["failure_class"] == "environment"` 且不产生返工单；
  2. 核验命令断言失败退出码 1 → 断言产出 `payload["followup"]` 含具体返工票据与修改路径约束；
  3. 核验命令退出码 0 → 断言输出文本包含 `build_openable_release_note` 生成的 `git checkout` 撤回命令。
```sh
OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= TSAGENT_LLM_PROVIDER=ollama \
  PYTHONPATH=.venv/lib/python3.12/site-packages python3 -m pytest -q \
  tests/test_codex_work_item.py tests/test_stage2_batch2_coding.py tests/test_stage2_batch3_rework.py
```

---

### Step 4：把记忆来源校验、彻底遗忘、黑洞隔离与失败教训接进记忆主路径

**目标**：让记忆防污染、彻底删除、黑洞不外泄和失败经验复用在真实读写路径上自动生效。

#### 4.1 记忆写入走来源门禁（J1）
- 修改 `agent/memory/persistence.py`（L127–140）：
  - 当 `decision.memory_type in {"fact", "preference"}` 时，不再直接绕过校验调 `_persist_fact(...)`，改为调用 `record_provenanced_fact(...)`（把 `decision.provenance["source_kind"]` 映射/透传为 `provenance`）；
  - 当 `record_provenanced_fact` 拒绝 `model_inference` 写入个人偏好/事实时，返回 `MemoryCommitEvidence(committed=False, reason_code="INFERENCE_NOT_PROMOTED", ...)`，而非静默写入。

#### 4.2 彻底遗忘（J5）
- 修改 `agent/service/service.py`（L3620 `forget_fact()`）：
  - 将内部调用从 `long_term.forget_fact(...)` 切换为 `long_term.forget_fact_completely(...)`，确保用户点击「忘记」后主表及关联历史记录全部清除。

#### 4.3 黑洞隔离（J7）
- 修改 `agent/service/service.py`（`_build_morning_brief` / `_collect_key_notifications`）与 `agent/project_cloud.py`（发往云端前）：
  - 在任何云端调用入口与晨报/摘要汇总入口，显式调用 `enforce_blackhole_isolation(...)` 检查目标上下文与来源是否标记为黑洞/私密，命中则阻断外发或自动过滤，确保黑洞内容仅限本机模型。

#### 4.4 失败教训记录与复用（J8）
- 修改 `agent/service/codex_work_item.py`：
  - 在 `execute_work_item()` 确认程序核验失败且记录错误特征时，调用 `record_failure_lesson(...)`；
  - 在下次针对同类项目派工构建提示词前，调用 `recall_failure_lessons(...)` 检索历史同类错误并附进 `instruction`（命中时在核验通过后调用 `mark_lesson_applied(..., applied=True)`）。

#### 4.5 清理 `agent/memory/long_term.py` 未接线函数
- 删除当前无生产调用方的：`record_memorable_moment`、`project_scope`、`update_scoped_preference`、`get_fact_history`、`get_scoped_preferences`。

#### Step 4 验收命令
```sh
OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= TSAGENT_LLM_PROVIDER=ollama \
  PYTHONPATH=.venv/lib/python3.12/site-packages python3 -m pytest -q \
  tests/test_memory*.py tests/test_stage2_batch4_duty_memory.py tests/test_stage3_batch4_memory_privacy.py
```

---

### Step 5：删除孤立模块与死代码 + 增加静态可达性防回退测试

**目标**：彻底清空评审指出的死代码，并用自动化测试锁死“以后绝不允许再出现零引用生产函数”。

#### 5.1 删除文件与清理死测试
1. 删除文件：
   - `agent/aesthetic.py`
   - `agent/duty.py`
   - `tests/test_stage3_batch5_aesthetics.py`
2. 清理 `agent/service/service.py` 中 1 节标注删除的 7 个孤立方法：`compare_candidate_versions`、`deliver_partial_result`、`route_artifact_to_workbench`、`build_publish_checklist`、`mobile_capture_idea`、`export_state_backup`、`restore_state_backup`。
3. 同步更新/删减旧的直通单测文件中对应已删函数的测试用例，并将剩余测试用例改造为**通过活路径（`AgentService` RPC / `WorkItemChat` / `execute_work_item` / `MemoryPersistence`）触发**：
   - `tests/test_stage2_batch1_scheduling.py`（保留并发搜索 B4 + 紧急插队 B7 活路径测试，删除已删的 `propose_work_plan` / `assign_single_writers` 测试）
   - `tests/test_stage3_batch1_lifecycle.py`（改走 `SidecarDispatcher` / `AgentService` Request DTO 调用）
   - `tests/test_stage3_batch2_evidence_eng.py`（删已删函数用例，保留通过活路径测去重、环境分流、发布说明）
   - `tests/test_stage3_batch3_delivery_duty.py`（删 `duty.py` 与已删服务方法用例，保留项目分账活路径测试）
   - `tests/test_stage3_batch4_memory_privacy.py`（改走 `MemoryPersistence` + `AgentService.forget_fact` + `enforce_blackhole_isolation` 活路径）

#### 5.2 新增静态可达性门禁 `tests/test_no_dead_wiring.py`
编写一个使用 Python `ast` 扫描 `agent/` 的测试：
1. 断言 `agent/aesthetic.py` 与 `agent/duty.py` 不存在；
2. 针对 Step 1–4 所有新接线的核心符号列表（如 `stop_work_item`、`search_work_items`、`merge_work_items`、`work_item_next_action`、`revise_work_item_goal`、`continue_work_item_instruction`、`get_morning_brief`、`deduplicate_evidence_facts`、`reconcile_evidence_conflicts`、`save_research_dossier`、`classify_failure_origin`、`build_openable_release_note`、`triage_review_findings`、`decide_verification_followup`、`record_work_item_cost`、`work_item_cost_summary`、`record_provenanced_fact`、`forget_fact_completely`、`enforce_blackhole_isolation`、`record_failure_lesson`、`recall_failure_lessons`），断言**每一个符号都在其定义文件之外的 `agent/` 生产模块中至少有 1 处非注释引用**。

#### Step 5 全量静态 + 离线回归命令
```sh
# 1. 静态可达性 + 全部相关单测（严禁调 DeepSeek）
OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= TSAGENT_LLM_PROVIDER=ollama \
  PYTHONPATH=.venv/lib/python3.12/site-packages python3 -m pytest -q \
  tests/test_no_dead_wiring.py tests/test_wire_schema.py tests/test_desktop_local_protocol.py \
  tests/test_work_items.py tests/test_project_research.py tests/test_codex_work_item.py \
  tests/test_stage2_batch1_scheduling.py tests/test_stage2_batch2_coding.py \
  tests/test_stage2_batch3_rework.py tests/test_stage2_batch4_duty_memory.py \
  tests/test_stage3_batch1_lifecycle.py tests/test_stage3_batch2_evidence_eng.py \
  tests/test_stage3_batch3_delivery_duty.py tests/test_stage3_batch4_memory_privacy.py

# 2. mypy 类型检查
PYTHONPATH=.venv/lib/python3.12/site-packages python3 -m mypy \
  agent/project_decision.py agent/project_research.py agent/service/codex_work_item.py \
  agent/service/service.py agent/service/wire_schema.py agent/service/local_protocol.py \
  agent/flash_budget.py agent/memory/long_term.py agent/memory/persistence.py agent/work_item_chat.py

# 3. Desktop 类型与单测
cd apps/desktop && npx tsc --noEmit && npx vitest run src/service/wireContract.test.ts src/workspaces/sun/omniWorkItems.test.tsx
```

---

### Step 6：落盘仓库内可复现真机端到端评测（Ollama）+ 如实重写验收文档

**目标**：彻底消除“不可复现的 7/7”，在仓库里留下任何人执行一条命令就能复现的真实模型端到端测试脚本和原始报告。

#### 6.1 新建可复现脚本 `scripts/eval/verify_live_wiring_e2e.py`
严格规则：
- 使用独立临时目录 `tempfile.TemporaryDirectory()`，**不碰 `~/.tsagent/runtime.db`**；
- 屏蔽全部云端 API key，固定连接本机 Ollama（`http://127.0.0.1:11434/v1`，默认 `OLLAMA_MODEL=qwen3:8b`，允许通过环境变量覆盖）；
- **所有用例必须经过真实 `SidecarDispatcher` JSON-RPC 协议或真实 `AgentService.start_run()` 自然语言入口，禁止直调底层函数凑数**；
- 至少包含以下 **6 个真实自然语言 / 全链路用例**，逐条打印耗时、模型名、自然语言输入、最终回复与数据库可观察状态：
  1. **Omni 自然语言捕获 + RPC 搜索 + RPC 合并 + 旧链接重定向**：通过真实 `start_run`（Ollama）自然语言录入 2 条旅行清单想法 → 通过 JSON-RPC `search_work_items` 搜出 → 通过 JSON-RPC `merge_work_items` 合并 → 通过 JSON-RPC `get_work_item(旧task_id)` 确认重定向到主事项且两条原话均保留。
  2. **Omni 小事当场做（不建事项）**：通过真实 `start_run`（Ollama）输入一段会议通知要求总结 → 断言直接返回摘要、事项表数量未增加。
  3. **目标改口 + 下一步提示 + 一句话继续 + 停止锁**：通过 JSON-RPC `work_item_next_action` → `revise_work_item_goal` 取消多余步骤 → `stop_work_item` 挂上停止锁 → 验证状态与事件落库真实生效。
  4. **协作研究活路径（真实 Ollama 分解 + 抽取 + 去重 + 资料夹 + 项目分账）**：起本地 `127.0.0.1` 临时静态 HTTP 源提供 2 篇含重复引文与版本差异的文档，经 `start_run` 触发 `WorkItemChat.research()`（真实调用本地 Ollama）→ 断言去重生效、`research-dossiers/<task_id>.json` 落盘且账本可读。
  5. **真实 Git + Seatbelt 核验分流与交付说明**：在临时 Git 仓库执行真实 `execute_work_item`——① 模拟环境报错退出，确认归类为 `environment` 不生成返工单；② 模拟程序测试失败，确认生成结构化返工决策并写入失败教训；③ 模拟通过，确认输出包含 `git checkout` 回退说明。
  6. **记忆防污染 + 彻底遗忘 + 晨报黑洞隔离**：经 `MemoryPersistence` 尝试写入 `model_inference` 被拒绝；写入合法事实后通过 JSON-RPC `forget_fact` 删除并断言 `list_facts` 为空；构造黑洞会话后调用 JSON-RPC `get_morning_brief` 断言晨报零泄露黑洞内容。
- 脚本运行结束后自动将完整 JSON 证据与人类可读 Markdown 报告写入 `realtest_reports/wiring-e2e-YYYY-MM-DD.md`（包含：完成数 / 总数 / 完成率 / 每条用例耗时 / 失败原因 / 所用模型标识 / 复现命令）。

#### 6.2 实际运行并归档报告
```sh
OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= TSAGENT_LLM_PROVIDER=ollama \
  PYTHONPATH=.venv/lib/python3.12/site-packages python3 scripts/eval/verify_live_wiring_e2e.py
```
> 若本机 Ollama 未启动或任何用例失败，**如实记录失败数与原始报错，严禁造假或回退成 mock 伪装通过**。

#### 6.3 修正历史汇总文档口径
更新以下两份文档，明确撤回「88/88 全部完成」与不可复现的「7/7（17.16s）」表述：
- `docs/quality/aelia-stage2-summary-2026-12-24.md`
- `docs/quality/aelia-stage3-summary-2026-12-24.md`

每份文档顶部加注「2026-12-25 接线与清理修订说明」，如实列明三类状态：
1. **已全链路接通并经可复现真机验证**（具体项清单 + 指向 `realtest_reports/wiring-e2e-*.md` 链接）；
2. **已按 AGENTS.md 原则删除，待后续有真实前端/调度入口时再按需重做**（明确列出 `aesthetic.py` K1–K8、`duty.py` I3–I6、`WorkPlan` 等）；
3. **尚未覆盖的现场长跑项**（真实 `codex` CLI 完整开发闭环、Mac mini 多日连续值班）。

---

## 3. 建议提交粒度（6 个干净提交，便于逐批审阅与回退）

1. `Step 1: wire core work-item lifecycle & morning brief through RPC, desktop UI, and Omni chat`
2. `Step 2: wire evidence dedup, conflict reconciliation, dossier persistence, and per-item cost into research path`
3. `Step 3: wire failure-origin triage, rework followup, release notes, and cross-model identity into coding path`
4. `Step 4: wire provenance guard, full forget, blackhole isolation, and failure lessons into memory path`
5. `Step 5: remove unwired dead modules (aesthetic, duty, orphan methods) and add static wiring reachability guard`
6. `Step 6: add reproducible Ollama live E2E eval script, archive report, and correct Stage 2/3 acceptance docs`

---

## 4. 最终交付检查清单（给编程模型自检）

- [ ] `agent/aesthetic.py` 和 `agent/duty.py` 已删除，`git status` 干净；
- [ ] `tests/test_no_dead_wiring.py` 通过，无任何零引用孤立公共函数；
- [ ] `scripts/gen_wire_types.py` 已运行，`wire.generated.ts` 与 `wire_schema.py` 完全一致；
- [ ] 桌面端 `npx tsc --noEmit` 与 Vitest 全绿，且页面仍保持极简（无臃肿表单）；
- [ ] `scripts/eval/verify_live_wiring_e2e.py` 已落盘进仓库、真实运行本机 Ollama，并产出 `realtest_reports/wiring-e2e-*.md`；
- [ ] `aelia-stage2-summary-2026-12-24.md` 与 `aelia-stage3-summary-2026-12-24.md` 已撤回不实宣称并如实标注完成边界；
- [ ] 全程未消耗 DeepSeek / Codex 云端额度，未触碰 `~/.tsagent/runtime.db`。
