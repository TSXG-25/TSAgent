# 霄的第三批实施与验收 · C1–C4 千问自主公开调研正式接入

2026-12-23 · 分支 `perf-refactor/2026-12-23`

本批将 Collector v3 验证过的公开资料调研能力正式接入生产 TSAgent（不新增多余模块、不破坏既有规划路径），打通 **C1–C4** 并在隔离数据库下用本机真实 Ollama `qwen3:8b` 完成端到端验收。

---

## 一、本批改动

1. **`agent/project_research.py`（核心 C1–C4 管道）**：
   - 新增 `_ask_local_research()`：原生支持 Mini `llama_cpp`（`TSAGENT_QWEN_PORT`）与本机 Ollama（`OLLAMA_BASE_URL` / `OLLAMA_MODEL`），全程零云端调用。
   - **C1 自主拆词**：`QueryPlan` / `TopicQuery` 由本地千问将公开课题自主拆成 `mechanism`（机制）、`project`（开源项目）、`skill`（已有技能）三类独立查询。
   - **C2 空结果换策略**：`_search_round()` 记录每轮各来源（GitHub / 免费额度核验后的 Tavily / DuckDuckGo）命中数；首轮为空时将空结果作为 Observation 回传千问，由模型自主缩短词、换角度或换语言发起第二轮检索，全过程记入 `attempts`。
   - **C3 分清网页与正文**：`_fetch_repo_documents()` 与 `collect_topic_evidence()` 仅从已实际拉取的完整正文（GitHub `git/trees` + `raw.githubusercontent.com` 原文、Tavily `raw_content`）按行号编号提取事实，机械校验 `(source_id, line)` 存在后附带原文短引文、URL、版本（commit SHA / 日期）、访问时间与 SHA-256；仅摘要结果一律隔离在 `leads`，不得进入 `facts`。
   - **C4 真实技能清单**：扫描仓库树定位 `SKILL.md`，机械过滤 `template` / `example` / `sample` / `fixture` 及占位正文；对真实 `SKILL.md` 用 `_parse_frontmatter()` 校验并由千问提取 `purpose`、`limits`、`required_tools`，保留原文链接与 SHA-256，全程只读不安装不创建。
   - 新增 `render_research_report()` 输出可追溯 Markdown 调研报告。
2. **正式 TSAgent Omni 入口接入**：
   - `agent/service/contracts.py`：`StartRunRequest` 校验 `metadata["project_research"]`（强制 Omni 直接用户请求与非空公开课题，最长 200 字，防止私人对话泄露到公网检索）。
   - `agent/service/context_factory.py`、`agent/orchestrator/planner.py`、`agent/work_item_chat.py`：接入 `WorkItemChat.research()`，将完整 `ResearchPacket` 持久化写入 `project.research` 事件并输出 Markdown 报告。

---

## 二、真实模型验收（本机 Ollama `qwen3:8b`）

隔离临时目录与独立 SQLite 数据库执行，屏蔽云端密钥，通过真实 `AgentService` + `SqliteRuntimeStore` 调用真实 `qwen3:8b` 完成 4 次推理（外部 GitHub/DDG 响应使用确定性测试夹具以复现首轮空结果、仅摘要数字与模板技能过滤）：

| 验收项 | 观察到的真实结果 | 结论 |
|---|---|---|
| **C1 自己想搜索词** | `qwen3:8b` 自主拆出 `mechanism`、`project`、`skill` 三类 3 条独立查询 | ✅ |
| **C2 空结果会换办法** | 第 1 轮 GitHub 0 命中后，第 2 轮自动缩短并重构全部 3 条查询词并命中目标仓库 | ✅ |
| **C3 分清网页和正文** | 从 README 核验提取 6 条事实（含 commit `9f8e7d6c5b4a`、SHA-256、URL、原文摘录）；仅摘要中的 `777%` 留在 `leads`，未进入 `facts` 或报告 | ✅ |
| **C4 找到真实技能** | 自动跳过 `templates/SKILL.md`，准确解析 `skills/independent-verifier/SKILL.md`（用途、只读限制、工具 `shell/git/read_file`），工作区 0 文件改动 | ✅ |

- **完成率：4/4（100%），耗时 39.81s，共 4 次本地模型调用**。
- **未覆盖的真实环境验证项**：上述验证对外部 GitHub/Tavily/DDG 响应使用了确定性夹具以稳定验证空结果重试与模板过滤；真实公网 GitHub API 速率限制、真实 Tavily 免费额度检索与 Mac mini Qwen4 35B 推理需在联网宿主机 / Mini 环境另行验证。

---

## 三、离线自动化回归

- `tests/test_project_research.py` + `tests/test_project_planning.py` + `tests/test_work_item_chat.py` + `tests/test_wire_schema.py`：**40 passed, 0 failed**（4.32s）
- `tests/test_v23c_*` + `tests/test_sqlite_runtime_store.py` + `tests/test_agent_loop.py` + `tests/test_work_items.py`：**78 passed, 0 failed**（2.78s）
- `tests/test_v23b_architecture_gate.py` + `tests/test_runtime_*`：**18 passed, 0 failed**（0.89s）
- `mypy` 检查 `agent/project_research.py`、`agent/work_item_chat.py`、`agent/service/contracts.py`：**0 error**
