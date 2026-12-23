# 第二阶段 · 第 2 批实施与验收 · E1–E5、H2、H8 独立开发副本、范围边界、额度门禁与急停

2026-12-24 · 分支 `perf-refactor/2026-12-23`

本批在既有 `agent/service/codex_work_item.py` 独立 Git worktree 机制上补齐 **E1–E5、H2、H8** 七项能力，并顺带修复了一个在测试中暴露的真实子串误判缺陷（`_verification_file` 将 `checklist.py` 误判为 `test_checklist.py` 的一部分）。

---

## 一、本批完成内容

1. **E2 派工前基线复现检查（`verify_baseline_check` / `BaselineCheckResult`）**：
   - 在 [codex_work_item.py](file:///Users/tsxg/Desktop/TSAgent/agent/service/codex_work_item.py) 新增 `verify_baseline_check()`：基于 `base_commit` 拉出干净临时 worktree，用与后续验收完全一致的 `verification_command` 跑通基线检查，证明旧版复现失败（`reproduced_failure=True`）、候选提交修好后通过（`exit_code=0`）且前后使用同一命令。
2. **E1 + E3 最小成品与独立副本隔离**：
   - 在真实 Git 隔离仓库中以「旅行清单（添加、勾选、重启保留）」实测：所有修改发生在独立 detached worktree，开发与验收全程原仓库文件与 `git status` 保持零改动；修好后同一条验收命令一次通过。
3. **E4 变更清单与测试/验收文件高亮（`_change_evidence` + `_verification_file`）**：
   - 增强 `_change_evidence()` 输出结构化 `file_entries`（`path / status / purpose / impact / affects_verification`）和 `verification_highlighted`。
   - 当改动涉及测试或验收命令文件时，运行摘要显式输出 `⚠️ 高亮提示：本次改动涉及测试或验收命令相关文件：...`。
   - 修复 `_verification_file()` 的 `path in command` 子串误判 bug，改为按命令词边界精确匹配，避免 `checklist.py` 因被 `test_checklist.py` 包含而被误标为测试文件。
4. **E5 越界改动阻断与明确点名**：
   - 复验并锁定 `WORK_ITEM_SCOPE_VIOLATION`：允许范围仅为 `checklist.py` 时擅自修改 `auth.py`，运行直接失败并列出越界文件名 `auth.py`，不生成候选提交、不可采用。
5. **H2 Codex 额度窗口快照预检门禁（`load_codex_quota_snapshot` / `check_codex_quota_gate`）**：
   - 在 [codex_work_item.py](file:///Users/tsxg/Desktop/TSAgent/agent/service/codex_work_item.py) 新增窗口快照校验，并在 [service.py](file:///Users/tsxg/Desktop/TSAgent/agent/service/service.py) 的 `start_work_item()` 派工前接入 `TSAGENT_CODEX_QUOTA_FILE`（默认保留 50% 额度，并按在途任务数折算）。
   - 快照不可读或折算后剩余不足阈值时直接暂停新派工（`PROVIDER_UNAVAILABLE`），并在错误信息中展示采样时间（`sampled_at`）。
6. **H8 停止真正生效且保留已有成果（`stop_work_item` + `auto_followup` 锁存）**：
   - 在 [service.py](file:///Users/tsxg/Desktop/TSAgent/agent/service/service.py) 新增 `stop_work_item()`，取消进行中 Run、锁存事项停止状态且完整保留已有核验回执与草稿（不破坏已终态 Run 的事件不可变约束）。
   - `_run_work_item()` 与所有 `auto_followup=True` 的迟到自动续派均检查停止锁存与取消状态，确保等待中的旧回复到达后绝不自动启动下一步。

---

## 二、验证结果（真实 Git 仓库 + macOS Seatbelt 沙箱核验）

- `pytest -q tests/test_stage2_batch2_coding.py tests/test_codex_work_item.py`：**24 passed, 0 failed**（18.34s，零云端花费）：
  - `test_e1_e2_e3_baseline_fails_then_isolated_worktree_fixes_same_check` ✅
  - `test_e4_highlights_verification_file_edits_and_lists_change_entries` ✅
  - `test_e5_out_of_scope_edit_rejected_and_names_file` ✅
  - `test_h2_codex_quota_gate_checks_windows_inflight_and_unreadable` ✅
  - `test_h8_stop_work_item_preserves_outputs_and_blocks_late_auto_followup` ✅
  - 全部 19 项既有 `test_codex_work_item.py` 回归 ✅
- `mypy agent/service/codex_work_item.py agent/service/service.py`：**0 error**。

### 未覆盖的真实环境项
- 本批在真实 Git 仓库与 macOS Seatbelt 沙箱中执行，但编码执行体使用测试替身代替真实 `codex` CLI 调用（避免消耗真实 Codex 额度）；真实 `codex` CLI 派工与返工闭环将在第二阶段第 4 批最终验收时按需验证。
