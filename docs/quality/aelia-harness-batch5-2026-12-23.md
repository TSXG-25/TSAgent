# 霄的第五批实施与验收 · H1、H3、H4、G1 费用账本、断点续跑、防重复计费与交付卡

2026-12-23 · 分支 `perf-refactor/2026-12-23`

本批在第四批（多模型协同研究）基础上补齐长期运行与交付闭环，落地 **H1、H4、H3、G1** 四项能力：复用现有 SQLite 预算账本、复用 `run_events` 耐久事实表（不新增多余数据库表）、坚持单一路径（移除签名探测兼容分支），让霄能够控制月度云端开销、拒绝重复扣费、崩溃后从断点续跑，并在 Omni 事项页直接展示成果、缺口与花费。

---

## 一、本批完成内容

1. **H1 月度 100 元云端预算账本与实时查询（`agent/flash_budget.py`）**：
   - 新增 `budget_snapshot()`，从本地 `flash-planning.sqlite` 汇总当月已结算（`settled=1`）、未结算预留（`settled=0`）、剩余额度与未结算笔数。
   - 沿用 `BEGIN IMMEDIATE` 原子预留机制：当 `已花费 + 已预留 + 本次预估上限 > 100 元（100_000_000 micro-CNY）` 时，在发出任何网络请求前直接报错阻断。
2. **H4 付费回执幂等复用与未结算阻断（`agent/flash_budget.py`、`agent/project_cloud.py`、`agent/project_research.py`）**：
   - 在 `flash-planning.sqlite` 扩展 `charges.request_digest` 字段并新增 `receipts` 表（按 `request_digest` 唯一键落盘已结算回复与回执）。
   - `project_cloud.ask()` 新增 `idempotency_key` 参数：
     - 命中已结算回执时，直接返回缓存结果并标记 `reused=True, upper_micro_cny=0`，零网络请求、不重复扣费。
     - 检测到同 `request_digest` 存在未结算预留（例如上次请求发出后进程崩溃、用量未知）时，报错阻断盲目重试（`存在未结算的同请求预留，请先查账确认用量后再继续`）。
   - `_review_research_round()` 为每轮 Flash 审查生成内容寻址的 `idempotency_key`（`research-review:r{round}:{sha256(payload)}`），确保重复提交相同审查包不会二次付费。
3. **H3 调研步骤断点落盘与重启续跑（`agent/project_research.py`、`agent/work_item_chat.py`）**：
   - `collaborative_research()` 新增 `checkpoint_path` 参数，并将 `completed_steps` 与 `resumed_from_checkpoint` 纳入 `CollaborativeResearchDraft`。
   - 每完成一步（`r{k}:research` 或 `r{k}:review`）立即通过临时文件原子替换写入 JSON 断点；进程崩溃或重启后以同一 `checkpoint_path` 重新执行时，直接复用已完成步骤（含已读 URL 集合），仅从第一个未完成步骤继续。
   - `WorkItemChat.research()` 按 `<store_dir>/research-checkpoints/<task_id>-<topic_hash>.json` 自动绑定确定性断点路径，并将路径写入耐久的 `project.research` 事件。
4. **G1 Omni 交付卡直出（后端投影 + Wire 代码生成 + 桌面端渲染）**：
   - `agent/runtime_store/sqlite.py` 新增 `latest_work_item_research()`，直接从 `run_events` 检索最新 `project.research` 耐久事件，不新增表。
   - `agent/service/contracts.py` 新增 `WorkItemDeliverySummary` 并挂载到 `WorkItemDetail.delivery`；`agent/service/service.py` 的 `get_work_item()` 负责投影交付摘要（运行 ID、状态、核验事实数、技能数、缺口列表、花费与完整报告正文）。
   - 通过 `scripts/gen_wire_types.py` 重新生成 `apps/desktop/src/service/wire.generated.ts`，同步更新 `types/service.ts`、`localAgentServiceClient.ts`、`i18n.ts` 与 `workspaces/sun/WorkItems.tsx`，在事项详情页直接渲染交付卡（含「打开交付记录」按钮、核验统计、缺口清单、人民币花费与可展开报告），无需用户翻原始日志。

---

## 二、离线自动化回归与类型检查

- Python 离线回归（屏蔽全部云端密钥）：
  - `tests/test_project_research.py`（含 H1 91+6+4 阻断、H4 重复审查零计费复用 + 未结算阻断、H3 第 3 步崩溃重启跳过第 1/2 步、G1 `get_work_item().delivery` 投影）+ `test_wire_schema.py` + `test_project_decision.py` + `test_project_planning.py` + `test_work_item_chat.py` + `test_sqlite_runtime_store.py` + `test_v23c_*` + `test_work_items.py`：**130 passed, 0 failed**（6.10s）
- Python 静态类型检查：
  - `mypy` 检查 `agent/flash_budget.py`、`agent/project_cloud.py`、`agent/project_research.py`、`agent/work_item_chat.py`、`agent/service/contracts.py`、`agent/service/service.py`、`agent/runtime_store/sqlite.py`：**0 error**
- Desktop 前端检查：
  - `npx tsc --noEmit`：**0 error**
  - `npx vitest run tests/dom/omniWorkItems.test.tsx tests/wireContract.test.ts`（含 G1 交付卡 DOM 渲染与点击打开校验）：**19 passed, 0 failed**（4.43s）

---

## 三、真实模型端到端验收（本机 Ollama `qwen3:8b`）

在隔离临时目录与独立 SQLite 数据库中执行 `verify_batch5_live.py`（屏蔽全部云端密钥，零云端花费，外部 GitHub/DeepSeek HTTP 使用确定性夹具以模拟第 3 步崩溃和预算边界）：

| 验收项 | 实测结果 | 结论 |
|---|---|---|
| H1 月度 100 元账本阻断 | 已花 ¥91 + 预留 ¥6 → 剩余 ¥3；新请求需 ¥4 在发网前报错拦截，`network_calls = 0` | ✅ |
| H4 幂等复用与未结算阻断 | 同 `idempotency_key` 两次调用仅发 1 次 HTTP，第 2 次 `reused=true, cost=0`；未结算预留请求被阻断 | ✅ |
| H3 真实 `qwen3:8b` 断点续跑 | Run 1 跑完 `r1:research` + `r1:review` 后在 `r2:research` 崩溃（`FAILED_TERMINAL`），断点记录 `next_step=r2:research`；重启新建 `AgentService` 执行 Run 2，完全跳过第 1 轮（`alpha-orchestrator` 全程仅拉取 1 次），完成 `r2:research` + `r2:review`（`resumed_from_checkpoint=true`） | ✅ |
| G1 Omni 交付卡投影 | `get_work_item()` 直接返回 `delivery`（`status=partial`、4 条已核验事实、缺口列表、`cost_micro_cny=0` 与完整协同报告正文） | ✅ |

- **完成率：4/4（100%），总耗时 80.47s（Run 1：42.88s + Run 2：37.15s）**。

---

## 四、未覆盖的真实环境验证项（留待第六批真实验收）

- **真实公网与 DeepSeek Flash 计费联调**：本批未调用真实 DeepSeek API 与真实公网 GitHub/Tavily；第六批正式课题将实测真实公网检索、DeepSeek Flash 扣费账本与同包复审不二次计费。
- **真实 Tauri 桌面应用界面操作**：本批桌面端以 `jsdom` DOM 测试覆盖交付卡渲染与点击事件；第六批将从正式桌面应用发起调研并在实际窗口中查看交付卡、缺口与花费。
- **8B 审查器保守度现象**：实测中本机 `qwen3:8b` 充当审查员时仍偏保守，未主动勾选 `covered_goals`（导致交付卡 `gaps` 同时展示审查员缺口与槽位缺口提示）；正式第六批将使用更强模型（Mini 35B / DeepSeek Flash）验证目标槽位覆盖质量。
- **Mac mini 发送状态**：按用户明确约定（「下次正式任务再让 minimac 做，不需要/离线的就不用传」），本批未打包也未向 Mac mini 发送离线测试包。
