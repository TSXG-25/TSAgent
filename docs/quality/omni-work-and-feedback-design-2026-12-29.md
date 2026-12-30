# TSAgent Omni · Work 快捷工作流、模型分工与全链路反馈技术设计文档

- **版本日期**：2026-12-29
- **基线提交**：`main` @ `609d7f3d1`
- **输入来源**：
  1. 产品决策确认（Work 开关化与默认直达改代码、核验命令可选、项目规划默认切 DeepSeek / 调研保持本地千问）
  2. 交互调研报告：[《霄收到我的话了吗？Omni 的 Chat 与 Work 反馈调研》](./omni-agent-feedback-research-2026-12-29.md)
- **架构约束**：遵循仓库 [AGENTS.md](../../AGENTS.md) —— 单一权威路径、最小结构改动、不堆防御性代码、不静默替换模型、隐私与黑洞隔离硬门禁、离线回归零云端消耗。

---

## 1. 背景与目标

当前 TSAgent 的 Work 与 Chat 已具备端到端执行能力，但在日常高频使用中暴露出两类结构性摩擦：

1. **流程过重与模型分工待升级**
   - Work 新建任务强制走「制定实施方案 → 方案确认卡 → 核验命令必填 → 确认开工」，哪怕只是小修两行代码也要先等一轮规划；底部连续输入框则缺少临时切回「先调研 / 先出方案」的开关。
   - 当前默认流程中调研与规划均走 Mini 本地千问（`sc117-qwen4-35b`），DeepSeek 默认完全不调用；用户期望**项目规划默认升级到 DeepSeek（`deepseek-flash`）**，调研继续由免费的本地千问承担。
2. **等待空档与状态失真（详见调研报告 §2）**
   - 离线 DOM 探针已复现 5 个反馈空档（`C1`、`C2`、`W1`、`W2`、`W3`）：Chat 已拿回 `runId` 却因等 `listArtifacts` 仍显示「想聊点什么？」；Work 提交/确认后按钮变灰却无承诺文案；`WorkItemResult` 因等空产物列表而吞掉已到达的进度事件；Chat 工具调用期间无助手状态行。
   - Work 顶栏、左侧事项列表、单轮时间线三处各自映射状态，导致 `pending`、`blocked`、`trial`、`review` 均可能错显为「正在实现已确认方案」；`prepared` 在工作树尚未创建前就报「已准备工作目录」；`candidate` 在核验进程未启动前就报「正在核验」。

### 设计总目标

1. **Work 交互收敛为「默认直达改代码，按需加调研 / 加方案」**：新建 Work 与底部连续输入框统一提供 `☐ 生成调研`、`☐ 生成方案` 两个默认不勾选的开关；`verification_command` 改为选填。
2. **明确并落定四角色模型分工**：调研 = 本地千问；项目规划 = DeepSeek（默认，可切本地千问）；派工决策 = 本地千问（直达模式直接跳过）；写代码/自测/交付说明 = Codex。
3. **建立「先见回显、再见变化、诚实状态」的全链路反馈体系**：消除 `C1–C2` 与 `W1–W3` 五个空档，统一状态投影口径，只依据真实事件和回执说话，不虚构进度、不增加额外模型调用。

---

## 2. 核心不变量与状态模型

### 2.1 Work 确认态的单一权威不变量

现行代码在多处将 `bool(item.verification_command)` 当作「该事项是否已确认执行范围」的代理条件。核验命令改为选填后，必须将权威不变量统一迁移到 **`allowed_paths` 非空**：

| 维度 | 变更前（隐式代理） | 变更后（单一权威） |
| --- | --- | --- |
| 后端是否已确认范围 | `bool(item.verification_command)` | **`bool(item.allowed_paths)`**（至少含 `(".")`） |
| SQLite 待确认查询 | `scope_requested = 1 AND verification_command = ''` | **`scope_requested = 1 AND allowed_paths_json = '[]'`** |
| 目标变更撤销确认 | 仅清空 `verification_command` | **同步清空 `allowed_paths_json = '[]'`、`verification_command = ''`、`aelia_managed = 0`** |
| 前端已确认判定 | `!!item.verificationCommand` | **`item.allowedPaths.length > 0`** |
| 是否运行宿主离线核验 | 总是运行（必填） | **`bool(attempt.verification_command)`**（空串跳过，非空照常运行） |

> **关键约束**：即使 `verification_command == ""` 跳过宿主 `_verify`，执行引擎仍完整走「隔离 worktree → 敏感文件与作用域过滤 → 候选提交 `item/<task_id>/<run_id>` → `manifest` & `_change_evidence` → 写入 `WorkItemVerificationRecord(command="", exit_code=0)`」主路径。由此，`adopt_work_item_version`（采用并写入项目）、`preview_work_item_version`（生成预览目录）、连续多轮 Git 衔接（`working_commit`）与编辑回退全部天然复用，零分支分叉。

### 2.2 Work 四象限执行流

```mermaid
flowchart TD
    Start["用户输入需求（新建 Work 或底部连续输入框）"] --> Mode{"检查两个开关（默认均不勾选）"}
    Mode -- "都不勾选（默认）" --> Direct["直达改代码：确认范围（核验命令可选）→ 直接启动 Codex"]
    Mode -- "仅勾选：生成调研" --> ResearchOnly["本地千问协同调研 → 落盘 dossier → 展示调研卡"]
    ResearchOnly --> NextChoice{"用户下一步"}
    NextChoice -- "直接开始修改" --> DirectWithRes["直达 Codex（自动附带脱敏调研摘要）"]
    NextChoice -- "基于调研生成方案" --> PlanOnly
    Mode -- "勾选：生成方案（可同时勾调研）" --> PlanWithOpt{"是否同时勾选调研？"}
    PlanWithOpt -- "是" --> QwenRes["本地千问调研（allow_flash=false）"] --> PlanOnly["DeepSeek 生成方案与 0–5 关键问题"]
    PlanWithOpt -- "否" --> PlanOnly
    PlanOnly --> ConfirmCard["方案确认卡（回答问题 / 可选填核验命令）"]
    ConfirmCard -- "按回答重新调研" --> QwenRes
    ConfirmCard -- "确认并开始执行" --> CodexExec["Codex 在隔离工作树执行并自测"]
    Direct --> Candidate["生成候选提交 + Diff 证据"]
    DirectWithRes --> Candidate
    CodexExec --> Candidate
    Candidate --> HasCmd{"配置了核验命令？"}
    HasCmd -- "是" --> HostVerify["宿主独立离线核验（发 verification_started 事件）"]
    HasCmd -- "否" --> SkipVerify["跳过宿主核验，如实标注待人工验收"]
    HostVerify --> Deliver["交付卡：已验证 / 未验证 / 试用方式 / 预览与采用"]
    SkipVerify --> Deliver
```

### 2.3 模型分工与数据边界

| 环节 | 默认模型 | 可切换项 | 隐私与预算边界 |
| --- | --- | --- | --- |
| 调研资料 / Skills / 案例（`WorkItemChat.research`） | **Mini 本地千问**（`sc117-qwen4-35b`） | 保持本地（`allow_flash=False`） | 零云端模型费；复用断点与 dossier |
| 项目规划（`make_plan` → `design`） | **DeepSeek**（`deepseek-flash`） | 折叠区可切 `local`（本地千问）、`kimi-k3`、`qwen3.8-max` | 经 `redact_sensitive_text` 脱敏 + `assert_no_blackhole_egress` 拦截黑洞记忆 + `flash_budget` 按 store 账本计量；缺 Key 快速失败不静默降级 |
| 云端独立复审（可选 `flash_design_review`） | 默认关闭（`allow_flash=False`） | 折叠区手动勾选，仍要求填写 `public_topic` | 仅手动勾选时触发 `plan_research` / `review_design` / `decide` |
| 技能筛选 & 托管返工决策（`skills` / `decide_assignment`） | **Mini 本地千问** | 保持本地（直达模式完全跳过 `decide_assignment`） | 零云端费用 |
| 代码编写、自测与交付正文（`_codex`） | **Codex**（设置中选定模型，如 `gpt-6-luna`） | 设置抽屉切换模型、推理强度与外部权限 | 清空 6 项云端 Key 环境变量；隔离工作树执行 |

---

## 3. 详细模块设计

### 3.1 模块 A：后端 Work 快捷执行与可选核验命令

#### 1. 契约与持久化
- **`agent/service/contracts.py`**
  - `ConfirmWorkItemRequest.verification_command: str = ""`：仅当非空时调用 `_required_identifier`，允许空串；`from_dict` 使用 `value.get("verification_command", "")`。
  - `StartWorkItemRequest.verification_command` 维持原约束（仅修正命令重跑核验时非空且必须绑定 `resume_run_id`）。
- **`agent/service/service.py`**
  - `confirm_work_item`（L1181）：移除 `if item.repository_root and not item.allowed_paths and not request.plan_run_id` 拦截，允许无方案直接确认；当 `request.plan_run_id` 非空时保留严格的方案匹配校验。
  - `start_work_item`（L1750、L1851）：将范围校验改为 `not item.allowed_paths`；仅在 `item.verification_command` 非空时查询 `recall_failure_lessons`。
  - `work_item_next_action`（L1255）：将待确认判定改为 `not item.allowed_paths`。
- **`agent/runtime_store/sqlite.py`**
  - `begin_work_item_plan`（L2176）：`if item.repository_root and not item.allowed_paths:`。
  - `update_work_item`（L2247–2255）：`draft_if_empty` 判断 `item.goal.strip() or item.allowed_paths`；目标变更时同步将 `allowed_paths_json` 置 `'[]'`。
  - 待确认决策查询（L2524）：改为 `WHERE item.scope_requested = 1 AND item.allowed_paths_json = '[]'`。
- **`agent/work_item_chat.py`**（L253、L289）
  - 状态播报与派发检查统一使用 `item.allowed_paths`。

#### 2. 无核验命令执行与调研摘要透传（`agent/service/codex_work_item.py`）
- **提示词适配**：
  - `attempt.verification_command` 为空时，向 Codex 说明「未设置宿主离线核验命令，请你在隔离工作树内自行验证修改并如实汇报验证方式与结果」。
  - 当跳过规划直接派工（`not attempt.saved_plan and not attempt.verify_only`）且 `prior_research_for_item(view.store, view.tenant_id, attempt.task_id)` 存在内容时，附加经 `redact_sensitive_text` 脱敏的精简建议与核心事实（总长硬上限 2,500 字符），避免「仅调研 → 直接改代码」丢失调研成果。
- **跳过基线与宿主核验**：
  - `_execute_attempt`：基线检查条件增加 `and attempt.verification_command`；候选提交后若 `not attempt.verification_command`，跳过 `verification_root` 创建与 `_verify`，直接生成 `exit_code = 0`、`output = "未配置宿主独立核验命令，已按 Codex 交付结果生成候选提交供人工验收。"`。
  - `execute_work_item`：当 `not receipt.command` 时，摘要写明「已完成修改并生成候选提交 `<sha>`（未配置宿主独立核验命令，请按下方说明查看并验收）」，严禁虚报「独立核验通过」。

### 3.2 模块 B：后端规划模型解耦（DeepSeek 默认 + 本地千问调研）

#### 1. `agent/project_planning.py`
- **`make_plan(..., planner: str | None = None, allocation=None)`**
  - 合法 `planner`：`{"local", *PROJECT_MODELS}`，非法值立即抛出 `ValueError`。
  - 默认值规则：`planner is None` 时，若 `allow_flash=True` 取 `DEEPSEEK_MODEL`，否则取 `"local"`（确保所有既有离线单测调用 `make_plan(..., allow_flash=False)` 保持 100% 离线零云端）。
  - `public_topic` 必填校验仅绑定 `allow_flash=True`（完整云端复审模式）；仅指定 `planner="deepseek-flash"` 生成方案时不强制额外输入 `public_topic`。
  - **云端安全与预算边界**：当 `planner != "local"` 时，先对 `material` 执行 `redact_sensitive_text`（并确保总负载在 `project_cloud.ask` 120KB 上限内，超限时优先裁剪 `项目节选`）；将 `allocation` 透传到 `_ask` → `project_cloud.ask`。
  - **`design()` 路由**：
    - `planner == "local"` → `_ask(..., stage="plan")`（本地千问）。
    - `planner == DEEPSEEK_MODEL` → `_ask(..., stage="flash_design", allocation=allocation)`（经 `_ask` 调 `project_cloud.ask`，保留现有测试对 `_ask` 的 monkeypatch 兼容性）。
    - 其他网关模型（`kimi-k3` / `qwen3.8-max`）→ `project_cloud.ask(..., model=planner, allocation=allocation)`。
  - 仅在 `allow_flash=True` 时执行 `plan_research`、`review_design` 与 `decide`；常规 DeepSeek 规划只发 1 次结构化 `flash_design` 请求。
- **`agent/work_item_chat.py` & `agent/orchestrator/planner.py`**
  - `WorkItemChat.plan()`：调研分支保持 `allow_flash=False`（本地千问）；规划分支读取 `spec.get("planner")` 并透传 `allocation=allocation_for_store(self.store.path)`；规划完成后将 `calls` 中的实际云端费用计入 `record_work_item_cost`。
  - `planner.py`（L388–399）：`research_request` 透传 `query_kinds=tuple(spec.get("query_kinds") or ())`，支持 Work UI 独立触发「仅调研」。

### 3.3 模块 C：后端精准里程碑事件补齐（消除长等待黑洞）

遵循调研报告 §5.1「只补可由执行位置证明的变化，不加循环报时、额外模型或虚构百分比」原则，在 4 处真实长耗时边界补发轻量级事件（零模型调用）：

| 位置 | 新增/修正事件 | 载荷字段 | 解决的问题 |
| --- | --- | --- | --- |
| `codex_work_item.py` 基线检查前 | `project.progress` (`stage="baseline_check"`) | `command` | 消除基线检查期间长达数十秒的无反馈空白 |
| `codex_work_item.py` `prepared` 阶段 | 修正前端文案为「已确认起点」；`worktree` 实际创建后才显示工作目录就绪 | 现有 `prepared` | 修正 `prepared` 早于工作树创建导致文案说早了的问题 |
| `codex_work_item.py` `_verify` 启动前 | `project.progress` (`stage="verifying"`) | `commit`, `command` | 区分 `candidate`（候选已生成，准备核验）与 `verifying`（测试进程已实际启动） |
| `project_research.py` 每轮调研结束 | `project.research_round`（通过可选回调持久化） | `round`, `max_rounds`, `facts_count`, `gaps_count` | 多轮千问调研不再全程静默，每完成一轮输出一条真实进展 |

### 3.4 模块 D：前端 Work 开关化 UI（新建卡 + 底部连续输入框）

#### 1. 新建 Work 卡片（`WorkBrief` in `apps/desktop/src/workspaces/sun/WorkItems.tsx`）
- 移除写死的 `✓ 制定实施方案（必须）`。
- 输入框下方放置两个独立开关，**默认均不勾选**：
  - `☐ 生成调研`（本地千问；勾选后展开可选子项：`寻找已有 Skills`、`参考优秀案例及开源项目`）
  - `☐ 生成方案`（默认 DeepSeek；勾选后在折叠区「规划模型」可切换 `deepseek-flash（默认）` / `local（本地千问）` / `kimi-k3` / `qwen3.8-max`，以及可选的「开启云端独立复审」）
- 三种提交模式与原地承诺文案：
  1. **均未勾选（默认）**：按钮为「直接开始修改」，折叠区可选填核验命令（默认空）与允许路径（默认 `.`）。提交后依次 `createWorkItem`/`reviseWorkItemGoal` → `confirmWorkItem(..., aeliaManaged: false)` → `startWorkItem(..., approvedModel: "codex")`，期间卡片原地显示分步状态（「正在保存任务…」→「正在确认项目目录…」→「正在提交 Codex 执行请求…」）。
  2. **勾选「生成方案」**（含或不含「生成调研」）：按钮为「生成方案」/「调研并生成方案」，走 `startPlan(..., { research, skills, examples, planner })`（默认 `planner: "deepseek-flash"`），期间原地提示「正在提交方案请求…」，完成后进方案确认卡（确认卡中 `verificationCommand` 非必填；「按回答重新调研」保留所选 `planner`）。
  3. **仅勾选「生成调研」**：按钮为「开始调研」，发起 `project_research`（`allow_flash: false`, `collaborative: true`, `query_kinds`），复用 `&planning=<runId>` 实时进度展示；完成后在事项页直接展示调研摘要、折叠报告以及「直接开始修改」和「基于调研生成方案」两个动作按钮。

#### 2. 底部连续输入框（`ContinueWork`）
- 输入框下方放置同款紧凑开关：**默认均不勾选**（`☐ 本次先调研`、`☐ 本次先出方案`）。
  - 都不勾 → 保持现有 `continueWorkItem` 直达路径，点击后原地显示「正在提交继续修改请求…」。
  - 勾「本次先出方案」（含或不含调研）→ 带最新有效轮次 `improveRunId` 调用 `reviseWorkItemGoal` + `startPlan(..., { research, planner: "deepseek-flash" })`，保留当前代码进展进入方案确认卡。
  - 仅勾「本次先调研」→ 不重置已确认范围与版本，直接发起 `project_research`（`fresh: true`, `allow_flash: false`），完成后 `onEnd` 立即触发 `refresh()` 更新 `data.delivery`。
- 发送成功后自动复位临时开关为未勾选，且保留用户延迟期间新输入的草稿不被旧回执清空。

### 3.5 模块 E：消除 5 个反馈空档（C1/C2/W1/W2/W3）与统一状态投影

#### 1. Chat 即时回显与慢请求解耦（解决 C1、C2 与停止按钮竞态）
- **本地乐观消息与幂等绑定（`RunThread.tsx` + `runController.ts`）**：
  - 按下发送后 1 帧内（目标 < 100ms）将用户原话加入当前会话的本地待发送列表（标「发送中」），立即清空旧草稿但不覆盖用户后续新输入；切会话按 `sessionId` 严格隔离不串消息。
  - `RunController.startRun` 拿到 `handle` 后立即将最小 `RunView`（含 `runId`、`request`、`status: "pending"`）写入 `this.runs` 并 `emit()`，原地替换本地乐观消息为已绑定 `runId` 的真实消息，**不再等待 `hydrateRun` 和 `listArtifacts`**。
  - `hydrateRun` 与 `applySnapshot` 中将 `listArtifacts` 与 `getRun`/`readEvents` 拆开：`getRun` + `readEvents` 返回即 `emit()` 更新界面，`listArtifacts` 异步回填且失败不吞已到达的事件与正文；若 `startRun` 成功后读取详情失败，显示「请求已收到，暂时读不到进度」并提供「刷新这次任务」（只读重拉，绝不重复发送写请求）。
- **Chat 单行工具活动（解决 C2）**：
  - 在 `RunThread.tsx` 对活跃运行（无流式正文且无最终输出时）按 `task_id` 配对 `task_started` / `task_completed` 事件（参考 `ThinkingChain.tsx:122`），渲染一行实时状态（例如「正在打开页面…」「已读取，正在整理」），历史工具步骤折叠进「查看过程 ▸」，回答到达后收起临时等待态；只根据实际事件字段生成文案，不凭空拼接域名或未读到的结论。
- **停止按钮与取消逻辑一致（`RunThread.tsx:142` + `runController.ts:215`）**：
  - `RunController.cancelRun` 允许取消 `pending` 与 `active` 两种状态；按钮点击后立即显示「正在停止」，收到确认后再显示「已停止」。

#### 2. Work 非阻塞进度与统一状态机（解决 W1、W2、W3 与 5 组错报）
- **非阻塞读取（`WorkItemResult.tsx:75`）**：
  - 拆分 `Promise.all([listArtifacts, readAllEvents])`：`getRun` 与 `readAllEvents` 返回即 `setView` 渲染进展，`listArtifacts` 独立异步补齐，慢或报错均不阻塞进度区显示；严格校验 `runId` 与事件序号，防旧轮回包覆盖新轮。
- **原地操作承诺（解决 W1、W2）**：
  - `WorkBrief`、`Confirmation`、`ContinueWork` 的 `submitting` 状态不再只禁用按钮，而是根据具体动作在原卡片就地展示对应中文提示（如「已保存要求，正在提交方案请求…」「已确认范围，正在提交执行请求…」）。
- **单一状态投影器（新增 `apps/desktop/src/workspaces/sun/workItemStatus.ts`）**：
  - 供 Work 顶栏、左侧事项列表、单轮详情共用，严格执行显示优先级：**需要我处理 → 连接异常或正在停止 → 当前实际动作 → 最近一次成果 → 展开详情**。
  - 明确映射表（彻底消除调研报告 §2.2 的 5 组错报）：

| 状态 / 阶段组合 | 统一展示文案 | 侧栏徽标 |
| --- | --- | --- |
| `status === "cancelling"` | 正在暂停… | 暂停中 |
| `status === "blocked"` | 已暂停推进（外露具体原因 / 待确认问题） | 待处理 |
| `status === "pending"`（无阶段） | 已接收，等待开始 | 排队中 |
| `stage === "baseline_check"` | 正在检查起点版本 | 运行中 |
| `stage === "prepared"` | 已确认起点，准备执行 | 运行中 |
| `stage === "coding"` | 正在修改代码 | 运行中 |
| `stage === "candidate"` | 候选已生成，准备核验 | 运行中 |
| `stage === "verifying"` | 正在独立核验候选版本 | 核验中 |
| `stage === "trial"` | 正在试用候选版本 | 试用中 |
| `stage === "review"` | 试用审查已有结论（展示具体结论） | 运行中 / 待处理 |
| 已完成且有核验命令（`exitCode === 0`） | 独立核验通过 | 待采用 / 已采用 |
| 已完成且无核验命令（`!receipt.command`） | 已完成修改，待人工验收 | 待采用 / 已采用 |

- **诚实交付与明确「采用」边界**：
  - 进度区采用「两行近况（当前动作 + 最近里程碑/文件数）+ 折叠摘要（如 `4 条命令，1 条失败`）」。
  - 交付卡「采用并写入项目」旁明确显示目标机器（本机 / Mac mini）与短路径；若因工作目录有未提交修改拒绝写入，直接给出「原目录未改动，请先打开预览目录」；仅当 `adoptWorkItemVersion` 返回成功后才显示已写入。
  - 浏览旧轮次而新轮次仍在运行时，只给「回到当前轮」入口，不把新轮状态混写到旧轮日志和文件列表上。

### 3.6 模块 F：初次引导、切回提醒与静默信号

- **轻量引导（不加弹窗）**：
  - Chat 欢迎区（[OmniLanding.tsx](../../apps/desktop/src/workspaces/sun/OmniLanding.tsx)）提供两条可点击示例（「把这段话改成简短通知」「对比这两个网页」），**只填入可编辑草稿，不自动发送**。
  - Work 未选目录时区分本机（「在这台 Mac 选择文件夹」）与远程（「在 Mac mini 选择项目」），并在禁用按钮旁说明「请先选择项目目录」。
- **切回提醒**：
  - 切到 Chat 标签时，`OmniTabs` 的 `Work` 标签显示待处理数量徽标（需用户确认方案、待决策或阻塞的事项数），避免切走后漏掉等待输入的工作。
- **静默与断连准确信号**：
  - 连接正常但超过 15 秒无新事件时，保留最后一条真实动作并显示「最近一次更新在 N 秒前」（不虚构百分比或剩余时间，不自动判卡死）。
  - 轮询/连接失败时明确显示「连接中断，任务状态待确认（上次更新：…）」，恢复后按原 `runId` 重读。
- **Codex 汇报提示词微调**（`_codex()` 已有系统提示词，不增加独立模型轮次）：
  - 约束长任务开头一句话说清先检查什么；出现影响目标的发现、调整方案或阻塞时简短更新；结束时给出最短试用步骤并如实列出未验证项。

---

## 4. 分期实施路线图

按依赖关系与用户体感收益拆分为 **4 个独立可验收批次**，每批完成后独立测试、审理、提交并上线 Mac mini：

| 批次 | 范围 | 涉及核心文件 | 核心验收标准 |
| --- | --- | --- | --- |
| **Phase 1**<br>Work 快捷流与 DeepSeek 规划 | 模块 A + B + D（确认态迁至 `allowed_paths`、核验命令可选、规划默认 DeepSeek / 调研保持千问、新建卡与底部输入框双开关、仅调研入口） | `contracts.py`, `service.py`, `sqlite.py`, `codex_work_item.py`, `project_planning.py`, `work_item_chat.py`, `planner.py`, `WorkItems.tsx`, `WorkItemResult.tsx`, `mockAgentService.ts`, `i18n.ts` | ① 默认新建/续做不经规划直达 Codex 且空核验命令可产出可采用候选；② 勾方案默认调 DeepSeek（按 store 隔离记账、不需 `public_topic`），勾调研仍走本地千问；③ 仅调研可产出资料夹并透传给后续直达编码 |
| **Phase 2**<br>消除 5 个等待空档（P0） | 模块 E.1 + E.2 非阻塞部分（Chat 乐观回显、`listArtifacts` 异步解耦、Chat 单行工具活动、Work 动作原地承诺文案、Chat `pending` 可取消） | `RunThread.tsx`, `runController.ts`, `WorkItemResult.tsx`, `WorkItems.tsx`, `i18n.ts` | ① 离线延迟探针重放 `C1 / C2 / W1 / W2 / W3` 全部 0 空档；② 暂缓服务 5 秒第一帧可见回显，期间新草稿不被清空，切会话不串；③ 读详情失败只重读不重复写 |
| **Phase 3**<br>统一状态机与精准事件（P1） | 模块 C + E.2 状态投影（`workItemStatus.ts`、后端 `baseline_check` / `verifying` / `research_round` 事件、两行近况、折叠命令带失败计数、诚实「采用写入 / 无核验」文案） | `workItemStatus.ts`（新）, `codex_work_item.py`, `project_research.py`, `WorkItems.tsx`, `WorkItemResult.tsx`, `i18n.ts` | ① 调研报告 §2.2 五组状态注入回归 5/5 一致；② 顶栏/侧栏/时间线口径统一；③ 不展开命令折叠区即可看清改了几个文件、命令有无失败、当前谁在等谁 |
| **Phase 4**<br>引导、切回与静默体验（P2） | 模块 F（Chat 可编辑示例、Work 目录区分文案、Work 标签待处理徽标、静默秒数与断连提示、Codex 汇报提示词微调） | `OmniLanding.tsx`, `SunWorkspace.tsx`, `WorkItems.tsx`, `RunThread.tsx`, `codex_work_item.py`, `i18n.ts` | ① 示例点击只填草稿不自动发；② Chat 下可见 Work 待处理数；③ 静默与断连提示准确不虚报；④ 完成一次真实隔离任务与五秒走查 |

---

## 5. 验证与度量方案

### 5.1 离线自动化门禁（每批必跑，零云端 / 零 Codex 额度）
1. **Python 回归与类型检查**：
   - `OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= TSAGENT_LLM_PROVIDER=ollama .venv/bin/python -m pytest -q tests/test_codex_work_item.py tests/test_project_planning.py tests/test_wire_schema.py`
   - `.venv/bin/mypy agent/project_planning.py agent/work_item_chat.py agent/service/codex_work_item.py agent/service/service.py agent/service/contracts.py`
2. **Desktop 类型检查与全量 Vitest**（含 `C1/C2/W1/W2/W3` 延迟探针回归、§2.2 五组状态回归、Phase 1 四象限交互回归）：
   - `cd apps/desktop && npx tsc --noEmit && npm test -- --run`
3. **契约与仓库卫生**：
   - 若涉及 Wire 契约改动，运行 `.venv/bin/python scripts/gen_wire_types.py` 确保零漂移；`git diff --check` 零问题；确认 `~/.tsagent/runtime.db` 与 `~/.tsagent/flash-planning.sqlite` 零写入。

### 5.2 真实场景与体感验收（按调研报告 §5.3）
- **同机客户端打点**：区分「界面未显示」与「模型/后端确实慢」，分别记录：点击 → 本地首次可见（目标 < 100ms）→ 拿到 `runId` → 首条真实事件到达 → 界面渲染（目标 < 250ms）→ 首段正文 / 首个可试成果。
- **真实模型端到端验收**（在隔离测试仓库完成，逐例记录任务结果与反馈结果）：
  1. Chat 短问答与读网页各 1 次（本地千问）；
  2. Work 默认直达改代码（不勾调研/方案、空核验命令）1 次；
  3. Work 勾「生成调研 + 生成方案」1 次（确认调研走千问、方案走 DeepSeek 1 次调用、确认后 Codex 执行并产出可试交付卡）。
- **五秒走查**：让未参与改动的人看 5 秒画面后确认四个问题无需展开日志即可回答——「我的话发出去了吗？」「霄做到哪了？」「要不要我动手？」「做好后在哪试？」

---

## 6. 风险与边界说明

1. **DeepSeek 费用与可用性**：默认规划切到 `deepseek-flash` 后，只有用户勾选「生成方案」时才产生极小额 DeepSeek 调用（单次 `flash_design`）；默认直达改代码与单独调研仍为 ¥0 云端模型费。若主机未配置 `DEEPSEEK_API_KEY` 或网络不可达，系统快速报错并提示用户可改选「本地千问」，绝不静默切换模型。
2. **无核验命令模式的质量边界**：跳过宿主离线核验后，候选提交由 Codex 自行验证并交付，界面必须如实标注「未配置宿主独立核验命令，待人工验收」，避免用户误以为通过了自动化测试。
3. **严格不引入额外模型调用**：Phase 2–4 的所有反馈与状态改善全部复用现有事件与极轻量执行位置打点，不新增汇报模型轮次、不伪造进度条百分比。
