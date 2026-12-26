# 霄的第二批整理与验收 · A1–A4、B3 与底层性能优化

> 2026-12-26 更新　Omni 统一使用模型返回的 `action="item.capture"` 等事项动作。收录以原话入库且尚未开始为准。复现命令及样本见[最新复验](aelia-repair-2026-12-26.md)。

2026-12-23 · 分支 `perf-refactor/2026-12-23`（回退备份分支 `backup/workstation-wip-2026-12-23`）

本批完成第二批目标 **A1–A4 + B3**（Omni 入口接想法、单选启动、目标卡删改同步、小事留本地、公开小纸条与自主派工判断），并合并本轮保功能底层性能优化与代码瘦身（净减约 1,297 行）。

---

## 一、本批完成内容

### 1. A1–A4 与 B3（Omni 入口与小纸条）
- **A1 随手记一下 / A2 点开始才动手**：复用 Omni 事项收集箱与 SQLite 持久化；仅对用户点名或点击「开始」的事项置 `scope_requested=True`，不触发额外派工或云端调用。
- **A3 目标卡删改同步**：
  - 前端 `apps/desktop/src/workspaces/sun/WorkItems.tsx` 新增目标卡编辑区（`+ 不做`、`+ 验收标准` 快捷插入）与派工预览。
  - 后端 `agent/service/codex_work_item.py` 从 `CodexWorkItemAttempt` 与派工 prompt 移除 `original_text`，确保用户在目标卡删掉的要求不会回流到实际派工单。
- **A4 小事当场做、留本地**：
  - `agent/local_qwen.py` 新增 `omni_configuration()`，`agent/service/service.py` 在 `origin_planet == "sun"` 且为用户发言时固定路由至本地 `llama_cpp`（配置 `TSAGENT_QWEN_PORT` 时）或 `ollama`，即使全局默认模型为云端也不走云端。
  - `agent/cognition/intent_engine.py` 移除 60+ 行硬编码浏览器操作关键词正则，`_FallbackLLM` 遵循 `application_llm.local_run`。
- **B3 公开小纸条与自主派工**：
  - `agent/project_planning.py` 与 `agent/project_research.py` 将调研输入收窄为公开范围卡片（`目标 / 重点 / 允许范围 / 交付 / 停止条件`），不透传私人对话与本地路径。
  - `decide_assignment` 改为由模型自主选择 `dispatch` / `plan` / `hold`，不再强制所有简单任务先走固定规划路径。
  - `agent/llm.py` 修复本地 loopback（`127.0.0.1` / `localhost`）走 `_openai_achat` 时继承系统代理的问题（`trust_env=False`）。

### 2. 底层性能优化与代码瘦身（零破坏）
- `agent/workspace_diff.py`：用剪枝 `os.scandir` + stat 元数据比对 + Git `HEAD` 懒加载替换未剪枝的 `rglob` + 全盘 SHA-256，本仓库快照耗时从 **16,373 ms 降至 51.7–79.2 ms（~200x–316x 提速）**。
- `agent/runtime_store/sqlite.py`：补齐 13 个复合二级索引（含 `idx_run_events_type` 覆盖索引）并启用耐久安全 PRAGMA（64 MB `cache_size`、`temp_store=MEMORY`、256 MB `mmap_size`，保持 `synchronous=FULL`）；5,000 行基准查询提速 **12x–171x**；抽离 `_row_to_record` 去重 10 个行映射方法。
- `agent/llm.py` / `agent/mcp/tools.py` / `agent/loop/runner.py` / `agent/skills.py`：按事件循环复用 `httpx.AsyncClient` 连接池；MCP 发现超时兜底（默认 8s，支持 `TSAGENT_MCP_DISCOVERY_TIMEOUT`）；Transcript 压缩降至 O(N)；工作区技能按 `mtime_ns` 缓存。
- `agent/service/contracts.py`：引入 `_ValidatedMixin` / `_ToDictMixin` / `_FromDictMixin` 迁移 100 个 DTO（减少 1,215 行），`wire.generated.ts` 保持字节一致。
- 删除 4 个全仓零引用死文件：`agent/next_action.py`、`agent/compat/artifact.py`、`agent/compat/conversation.py`、`agent/compat/event_bus.py`。

---

## 二、AGENTS.md 十条原则自审

- 未新增不必要的抽象层或业务拦截；移除了浏览器硬编码关键词正则和强制规划分支。
- 保留了工作区权限边界、SQLite `synchronous=FULL` 耐久契约、云端隐私隔离和预算/范围控制。
- `mypy` 检查 `agent/service/contracts.py`、`agent/runtime_store/sqlite.py`、`agent/workspace_diff.py`、`agent/work_item_chat.py`、`agent/local_qwen.py` 均 0 报错；前端 `npx tsc --noEmit` 0 报错。

---

## 三、真实模型端到端验收（本机 Ollama `qwen3:8b`）

隔离临时目录与独立 SQLite 数据库执行，屏蔽所有云端 API Key，通过真实 `AgentService` + `SidecarDispatcher` 运行：

| 验收项 | 场景 | 耗时 | 可观察结果 | 结论 |
|---|---|---:|---|---|
| A1 | 记下「以后想做个旅行相册，先不要开工」，关闭并重开数据库 | 10.38s | 原话完整保留，`scope_requested=False`，派工 Run=0 | ✅ |
| A2 | 同用户 3 条想法，仅点名启动旅行相册确认范围 | 15.46s | 库中 3 条仅旅行相册 `scope_requested=True`，其余 2 条未动 | ✅ |
| A4 | 全局默认切为 `deepseek` 且断云，在 Omni 要求一句话总结会议通知 | 14.30s | 实际路由 `ollama`，回答含周四/下午三点/北楼402，事项数 3→3 不变 | ✅ |
| A3+B3 | 原话含「公开分享」，目标卡改为「不做：不联网」，核对派工单 | 0.16s | `CodexWorkItemAttempt` 无 `original_text`，派工文本不含「公开分享」，含范围与「交付后停止」 | ✅ |

**完成率：4/4（100%）**。本组为 4 条固定自然语言样本，验证功能主链连通，不替代长期多变措辞的稳定性统计；尚未在 Mac mini 的 Qwen4 35B 上复跑（待 Mini 验收包回传）。

---

## 四、离线与宿主机自动化检查

- 宿主机 `tests/test_codex_work_item.py`（含 `sandbox-exec` 核验）：**19 passed, 0 failed**（18.43s）
- 离线核心 Runtime / SQLite / Wire Schema / AgentService / AgentLoop / Mars Devloop / Skills / Intent / LLM：**292 passed, 0 failed**
- 离线 MCP / v23b / v23d / Checkpoint / RunResume：**79 passed, 0 failed**
- 桌面端 DOM 测试 `apps/desktop/tests/dom/omniWorkItems.test.tsx`：**9 passed, 0 failed**；其余离线前端单测 35/37 文件 254 用例通过（仅需宿主 socket 的 `miniBridge` 与 `localAgentServiceClient LC16` 在沙箱外验证）
