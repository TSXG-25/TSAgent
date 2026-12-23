# 霄的第六批真实验收 · 第一阶段全链路实测（桌面端 + Mini 35B + 公网 GitHub + DeepSeek Flash）

2026-12-23 · 分支 `perf-refactor/2026-12-23`

本批执行第一阶段最终真实验收：不代替霄检索、整理或审查，完全从正式 TSAgent 桌面前端（`http://127.0.0.1:4176/#/w/sun`）连接真实 Sidecar（`http://127.0.0.1:8766`），由 **Mac mini `sc117-qwen4-35b`**（经 SSH 端口转发 `127.0.0.1:18084`）负责公网检索、阅读原文与技能提炼，由 **真实 DeepSeek Flash** 负责云端审查、项目差异对比与缺口判定，最终在桌面端事项页核验交付卡与真实账本。

---

## 一、验收前补齐的最小接线与验收中定位并修复的真实缺陷

1. **桌面端「公开协同调研」入口**（[WorkItems.tsx](file:///Users/tsxg/Desktop/TSAgent/apps/desktop/src/workspaces/sun/WorkItems.tsx)、[i18n.ts](file:///Users/tsxg/Desktop/TSAgent/apps/desktop/src/app/i18n.ts)）：
   - 在事项详情页挂接「霄 · 公开协同调研」表单（公开调研主题、可选多行目标清单、DeepSeek Flash 授权勾选框与「开始公开调研」按钮），通过 `metadata.project_research` 发起真实协同调研。
2. **本机直连 Mac mini 35B 配置**（[local_qwen.py](file:///Users/tsxg/Desktop/TSAgent/agent/local_qwen.py)、[llm.py](file:///Users/tsxg/Desktop/TSAgent/agent/llm.py)）：
   - `local_qwen.endpoint()` 支持可选 `TSAGENT_QWEN_HOST`（默认 `127.0.0.1`），并在 `llm.py` 对 `api_key == "local"` 保持 `trust_env=False`，避免本机代理劫持本地/局域网推理请求。
3. **真实验收中暴露并根治的云端代理 Bug**（[project_cloud.py](file:///Users/tsxg/Desktop/TSAgent/agent/project_cloud.py#L65)）：
   - 首次调用真实 DeepSeek Flash 时在 `.venv` 异步客户端复现 `ConnectError(EndOfStream())`。根因是 `project_cloud.py` 使用 `httpx.AsyncClient(trust_env=False)` 绕过了本机系统代理（`http://127.0.0.1:1082`），与 `agent/llm.py` 的云端客户端行为不一致。
   - 修复为 `trust_env=True` 后，DeepSeek Flash 一次返回 `200 OK`，同时前 3 次建连失败的预留票据（账本 #49–#51）均自动按 ¥0 结算，未泄露任何额度。

---

## 二、真实研究课题与全链路执行记录

- **桌面端录入原话**：`调研优秀的个人 Agent 协调架构、开源实现和现有 Skills，为 TSAgent 提出具体改进方案`
- **事项 ID**：`task-326b67274ad34a7b9a63b849e4c9deae`（隔离验收库，未污染 `~/.tsagent/runtime.db`）
- **公开调研主题**：`个人 Agent 协调架构、任务派工、独立验收与现有 SKILL.md 开源实现`
- **目标槽位**：
  - `G1`：主流个人 Agent 协调架构与任务派工机制
  - `G2`：独立验收与失败返工机制
  - `G3`：可直接参考的开源 SKILL.md 技能实现

### 执行过程与关键证据

| 阶段 | 执行者 | 实测结果 | 耗时 / 费用 |
|---|---|---|---|
| 首轮公开调研（`r1:research`） | Mac mini `sc117-qwen4-35b` + 公网 GitHub | 执行 16 次检索、读取 15 份真实原文（`geekjourneyx/md2wechat-skill`、`itsthecsguy/ratchet`、`bergside/awesome-design-skills`、`SnailSploit/Claude-Red`），核验 **16 条原文事实 + 4 份真实 `SKILL.md`**，写入 H3 断点 | 204.82s / ¥0 |
| H3 断点续跑（跳过 `r1:research`） | TSAgent Sidecar | 修复 `project_cloud.py` 重启 Sidecar 后在桌面端重新点击「开始公开调研」，直接跳过 204.82s 首轮调研，进入 `r1:review` | `resumed_from_checkpoint=true` |
| 首轮云端审查（`r1:review`） | 真实 **DeepSeek Flash** | 采纳 16/16 条事实；诚实标记 `G3=covered`、`G1=missing`、`G2=missing`；产出 `md2wechat-skill` 差异对比（缺失列标「未知」）与 3 条带依据建议；写入 H4 幂等回执 `f032a4b286f6` | 账本 #52 · **¥0.0201**（`20,072` micro-CNY） |
| 第 2 轮定向补查（`r2:research`） | Mac mini `sc117-qwen4-35b` + 公网 GitHub | 针对 Flash 指出的缺口执行 8 次检索，0 份新增文档；触发 C5 零新增止损，跳过第 2 轮 Flash 审查未二次扣费 | 续跑总计 38.01s / ¥0 |
| 正式桌面端交付卡（G1） | TSAgent Studio（`127.0.0.1:4176`） | 事项页直接展示 `Delivery card · partial`、核验 16 条事实与 4 份技能、完整缺口清单、费用 **`¥0.0201`**；展开报告与点击「打开成果」均正常跳转至 `#724374280e594de6b852ff6d42caa86f` | ✅ |

- **霄产出的完整 14,105 字真实研究报告已原样归档**：[aelia-batch6-real-research-report-2026-12-23.md](file:///Users/tsxg/Desktop/TSAgent/docs/quality/aelia-batch6-real-research-report-2026-12-23.md)

---

## 三、真实云端预算账本核对（`~/.tsagent/flash-planning.sqlite`）

| 指标 | 验收前 | 验收后 | 变化 |
|---|---|---|---|
| 当月限额 | ¥100.0000（`100,000,000`） | ¥100.0000（`100,000,000`） | 0 |
| 当月已结算支出 | ¥2.6473（`2,647,296`） | ¥2.6674（`2,667,368`） | **+¥0.0201**（`+20,072`） |
| 当月未结算预留 | ¥79.1549（`79,154,924`，8 笔） | ¥79.1549（`79,154,924`，8 笔） | **0 泄露** |
| 当月剩余可用额度 | ¥18.1978（`18,197,780`） | ¥18.1777（`18,177,708`） | -¥0.0201 |
| H4 幂等回执 | — | `f032a4b286f6`（`charge_id=52`）已落盘 | 同包复审零扣费 |

---

## 四、真实运行暴露的可改进观察（供后续迭代，未粉饰）

1. **第 2 轮定向补查查询词过长导致 GitHub 0 命中**：Mini 35B 在 `r2:research` 生成了 7–11 个英文单词的长串查询（GitHub `/search/repositories` 默认对全部词取逻辑与），导致 4 组查询均 0 命中；且第 2 轮 `max_retry_rounds=1`，未能再自动缩词重试。后续可在研究提示词中约束 GitHub 检索词控制在 2–4 个核心词，并将第 2 轮空命中重试上限保持为 2。
2. **G1 交付卡缺口字段去重**：当审查员缺口与 D5 目标槽位缺失同时存在时，交付卡中 `Gaps` 会同时列出审查员建议与 `目标缺失：G1/G2`；后续可在交付卡投影层做展示截断或按条分项渲染，提升可读性。
3. **本批使用 Vite 桌面端 + 真实 HTTP Sidecar 验证**：Tauri 原生外壳打包（`tauri dev`）与原生文件对话框未在本轮触发，留待第二阶段自主开发联调时覆盖。

---

## 五、回归门禁

- Python `pytest`（`test_project_research.py` + `test_project_decision.py` + `test_project_planning.py` + `test_work_item_chat.py` + `test_wire_schema.py`）：**67 passed, 0 failed**
- Python `mypy`（`agent/local_qwen.py`、`agent/project_cloud.py`、`agent/project_research.py`）：**0 error**
- Desktop `npx tsc --noEmit` + Vitest（`omniWorkItems.test.tsx`、`wireContract.test.ts`）：**0 error，20 passed, 0 failed**
