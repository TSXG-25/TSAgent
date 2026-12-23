# 霄的第四批实施与验收 · C5–C6、D1、D3、D5 多模型协同研究

2026-12-23 · 分支 `perf-refactor/2026-12-23`

本批在第三批（C1–C4）基础上接通 **千问 + Flash 多模型协同** 与统一交接协议，落地 **D1、C5、C6、D3、D5** 五项核心能力，并复用现有 `agent/project_cloud.py` 计费通道与 `WorkItemChat` 持久化事件流（未新增多余模块）。

---

## 一、本批完成内容

1. **D1 统一交作业格式（`WorkRecord` + `derive_work_status`）**：
   - 在 `agent/project_research.py` 定义统一 `WorkRecord`（`worker / role / status / did / confirmed / evidence / inferences / gaps / next_step / question_for_user / covered_goals / cost_micro_cny`）。
   - `derive_work_status()` 机械区分 `completed`、`partial`、`failed`、`needs_user` 四种状态，防止存在缺口或失败时误报完成。
   - `work_record_from_research_packet()` 将第三批研究员产物直接投影为统一交接记录，后续接入 Gemini、Kimi 或 Luna Max 可沿用同一结构。
2. **C5 按缺口定向补查与防重读/防重复计费（`collaborative_research`）**：
   - 扩展 `_fetch_repo_documents()` 与 `collect_topic_evidence()` 支持 `exclude_urls`、`focus_gaps`、`previous_queries`。
   - 第一轮已读完整正文的 URL 记录到 `read_urls`，第二轮及后续轮次在 HTTP 拉取前直接跳过，不重复读取、不重复提取、不重复收费。
   - 若后续补查轮次未获得任何新增事实或技能（`new_evidence == 0`），自动停止并跳过对未变化证据的重复 Flash 审查。
   - 当 `allow_flash=True` 时走 `agent/project_cloud.ask(model="deepseek-flash")`（受月度预算账本约束、仅外发公开事实）；默认 `allow_flash=False` 走本地千问审查，零云端花费。
3. **C6 项目差异并排对比（`ProjectComparisonRow` + `_ground_comparisons`）**：
   - 按 `delegation`（谁派工）、`verification`（谁验收）、`failure_handling`（失败后怎么办）并排对比开源项目。
   - 机械核验每格的 `evidence_ref`：指向已采纳原文事实时自动挂载可点击原链接；缺失或指向无效编号时强制归零为「未知」，杜绝凭空补格。
4. **D3 事实与建议分栏（`EvidenceFact.source_type` + `RecommendationItem`）**：
   - `EvidenceFact` 增加 `source_type: Literal["documented", "verified_run"]`（公开文档一律标「文档写了」，与「我们试过了」严格区分）。
   - `RecommendationItem` 机械校验 `evidence_refs` 必须全部落在已采纳事实中，无证据建议直接过滤。
   - `render_collaborative_report()` 将左栏（已核验证据事实）与右栏（霄的建议与验收方法）明确分栏呈现。
5. **D5 按目标逐项拼齐、缺项留空并点名（`assemble_work_records` + `GoalSlotResult`）**：
   - 按目标槽位 `G1..Gn` 汇总多执行者 `WorkRecord`；即使多个执行者同时交付了第四项，只要无人覆盖第二项，第二项仍显式标为 `missing` 并列入 `missing_goals`；失败状态的 `WorkRecord` 不得认领任何目标槽位。
6. **Omni 事项入口接入**：
   - `agent/service/contracts.py`、`agent/orchestrator/planner.py`、`agent/work_item_chat.py` 支持 `metadata["project_research"]` 中的 `allow_flash`、`goal_items`、`collaborative`、`max_collab_rounds` 参数，持久化写入 `project.research` 事件并返回协同调研报告。

---

## 二、离线自动化回归

- `tests/test_project_research.py`（含 D1 四态校验、D5 双执行者重叠覆盖与缺项保留、C5 四篇不重读与零新增跳过 Flash 计费、C6 无效引用归零为未知、D3 无证据建议过滤与文档/实测标记、Omni `AgentService` 持久化）+ `test_project_planning.py` + `test_work_item_chat.py` + `test_wire_schema.py`：**44 passed, 0 failed**（4.51s）
- 核心 Runtime / SQLite / AgentService / AgentLoop / 架构门禁：`tests/test_v23c_*` + `test_sqlite_runtime_store.py` + `test_agent_loop.py` + `test_work_items.py` + `test_v23b_architecture_gate.py`：**81 passed, 0 failed**（3.02s）
- 桌面端 `npx tsc --noEmit` + `omniWorkItems.test.tsx`：**0 error，9/9 passed**
- `mypy` 检查 `agent/project_research.py`、`agent/work_item_chat.py`、`agent/service/contracts.py`：**0 error**

---

## 三、真实模型端到端验收（本机 Ollama `qwen3:8b`）

隔离临时目录与独立 SQLite 数据库，通过真实 `AgentService` 运行两轮协同调研（本地 `qwen3:8b` 兼任研究员与审查员，屏蔽全部云端密钥，外部 GitHub 响应使用双仓库确定性夹具以复现第 2 轮补查）：

| 验收项 | 实测结果 | 结论 |
|---|---|---|
| D1 统一交接记录 | 产成 4 条 `WorkRecord`（`qwen-researcher-r1/r2`、`qwen-reviewer-r1/r2`），状态均为合法枚举 | ✅ |
| C5 不重读首轮文档 | `alpha-orchestrator/README.md` 仅拉取 1 次，第 2 轮只新增拉取 `beta-verifier/README.md` | ✅ |
| C6 对比表可溯源与未知处理 | 输出双项目对比行；8B 模型未给 `evidence_ref` 的格子被机械兜底为「未知」，无伪造链接 | ✅ |
| D3 事实与建议分栏 | 采纳 4 条原文事实（标「文档写了」）并生成 2 条带依据建议（标「霄的建议」），两栏分离 | ✅ |
| D5 缺项显式点名 | 3 个目标槽位完整列出，无资料支撑的 `G2（多机分布式共识锁机制）` 保持 `missing` | ✅ |

- **完成率：5/5（100%），耗时 117.59s**。
- **诚实记录的 8B 能力局限与未覆盖真实场景**：
  - 本机 8B（`qwen3:8b`）充当审查员时较保守，部分对比格未填整数 `evidence_ref` 亦未主动填 `covered_goals`（机械门禁如实降级为「未知 / missing」，未放行无据声明；已在本批补充提示词整数示例，实际生产由主力机 DeepSeek Flash 或 Mini 35B 承担审查）。
  - 真实 DeepSeek Flash 云端调用与计费扣减、真实公网 GitHub/Tavily 多轮补查将在第五/六批正式端到端验收时实测（本次遵循少用 DeepSeek 真实 API 原则且未向 Mini 传离线测试包）。
