# 第二阶段 · 第 3 批实施与验收 · F1–F6、G3–G5 独立复验、有界返工与版本连续性

2026-12-24 · 分支 `perf-refactor/2026-12-23`

本批补齐第二阶段第 3 批全部 9 项能力（`F1–F6`、`G3–G5`），复用现有独立验证 worktree、版本采用与已阅机制，并在 `agent/project_decision.py` 与 `agent/service/service.py` 补齐缺失的复验决策与定向续做路径。

---

## 一、本批完成内容

1. **F1 独立干净副本复测覆盖自述成功**：复验锁定 `codex_work_item.py` 独立 `-check` worktree 校验：开发者自称全部通过但复测失败时，运行记录为 `FAILED_TERMINAL`、核验退出码非零且不可采用。
2. **F2 分清没做与没查 + F4 旧通过不盖新版章（`decide_verification_followup`）**：
   - 仅当核验回执精确匹配 `latest_candidate_commit` 且 `exit_code == 0` 时才放行 `deliver`；旧版本通过记录绝不能给新提交盖章。
   - 候选提交缺少核验记录时返回 `action="recheck_only"`（不重派开发）。
3. **F3 结构化错题退回单（`ReworkTicket`）**：附带 `candidate_commit`、复现命令、期望结果、实际输出与须保持原样的已通过要求清单，定向退回原执行者。
4. **F5 小建议不挡交付（`triage_review_findings`）**：仅绑定已确认验收条件或存在具体风险（`risk != "none"`）的意见进入 `blocking`；十条配色/润色等非要求建议归入 `advisory_backlog`，`blocks_delivery=False`。
5. **F6 达到返工上限即停**：`rework_attempts_used >= max_rework_attempts` 时返回 `action="stop_limit_reached"`，明确交代最后可用版本与原因，停止循环花钱。
6. **G3 看过不等于采用 + G4 选哪版沿用哪版**：在双项目真实 Git 仓库 + SQLite 重启场景中验证：采用 v2 后 v3 失败，对 v3 调用 `review_work_item_result` 清提醒后采用版仍为 v2；关闭并重建 `AgentService`（模拟重启），v4 起点精确等于 v2 的 `candidate_commit`。
7. **G5 一句话继续仅改当前项目采用版（`continue_work_item_instruction`）**：在 [service.py](file:///Users/tsxg/Desktop/TSAgent/agent/service/service.py) 新增 `continue_work_item_instruction()`，保持已确认范围不失效，将续做短句（如「把按钮再大一点」）注入本次尝试的 `feedback` 并从当前采用版继续，旁边项目 B 的事项与仓库保持零改动。

---

## 二、验证结果

- `pytest -q tests/test_stage2_batch3_rework.py tests/test_project_decision.py`：**24 passed, 0 failed**（2.70s，真实 Git + macOS Seatbelt 沙箱，零云端花费）。
- `mypy agent/project_decision.py agent/service/service.py`：**0 error**。
