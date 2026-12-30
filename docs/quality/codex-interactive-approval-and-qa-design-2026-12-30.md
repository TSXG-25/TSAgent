# TSAgent Work · Codex 双向交互方案（提问回复、运行中授权与会话续接）

- **版本日期**：2026-12-30
- **基线提交**：`main` @ `7c1ab10d5`
- **已验证协议基线**：本机与 Mac mini 安装的 `codex-cli 0.180.0-alpha.5.1`（`codex app-server generate-json-schema` 实测确认）
- **架构原则**：遵守 [AGENTS.md](../../AGENTS.md) —— 单一权威执行通道、复用现有 `WAITING_USER` 与 `run_approvals` 持久化基础设施、不引入额外模型轮次、不弱化隔离工作树与密钥边界。

---

## 实施核对与边界

以下设计描述来自改动前的基线。落地时核对了本机 CLI 的 JSON Schema、功能开关和隔离握手，有几处需要区别对待。

- 本机默认关闭普通模式提问工具。Work 在自己的 app-server 子进程中打开提问及权限请求工具，显式选择用户审批。工具可用不保证模型一定发问，全权限模式下也不保证每条受限操作都会被拦下。
- 原回收查询没有覆盖等待审批，原待处理审批也不携带事项编号。现在仅对 Codex 的失效等待执行租约回收，普通审批不受影响。以事项编号关联待处理入口，可从 Chat 切回对应工作。
- 非结构化的文字答复不能证明 Codex 在提问。没有文件改动时只提示可以继续回复，不生成核验记录。回复走下一次派工，结构化回答则继续同一回合。
- 授权中的 session 是当前 Codex 执行会话。继续工作时会重建进程，不承诺继承上轮授权。全权限模式下，工作树提供版本隔离，无法提供操作系统级文件隔离。
- 密码框答案只经当前后端进程转交。TSAgent 审批表用脱敏标记替换私密答案，普通事件不写答案。不能据此保证外部 Codex 服务或其历史记录不保留内容。不要把账号密钥作为普通问答提交。
- 进程重启无法复活原来的阻塞请求。正常关闭时中断等待并保存允许范围内的草稿。意外断电后，租约过期才会标记中断，遗留工作树供检查，未保存的文件不会自动成为下一轮起点。
- 本机隔离 CLI 只做了 initialize、临时 thread/start 与关闭，未发送 turn/start。离线模拟覆盖了回合交互，文末两项真实模型验收仍需单独进行。

## 1. 背景与要解决的三个真实问题

当前 [codex_work_item.py](../../agent/service/codex_work_item.py) 使用单向非交互的 `codex --ask-for-approval never exec`，发完提示词即关闭 `stdin`。在真实使用（包括 `2DGAME` 实测）中暴露出三个直接影响体验的问题：

1. **Codex 主动提问接不住**：Codex 想向用户提选择题或确认方案时，无法暂停等待回复，只能把选项打印成普通文本后退出；未改文件时宿主会报红色失败 `WORK_ITEM_NO_CHANGES`。
2. **需要授权时无法中途放行**：关闭外部权限进入沙箱模式后，Codex 遇到需联网、装包或越界命令时直接被拒绝，无法向用户发起「仅本次允许 / 本轮允许 / 拒绝」审批；遇到旧事项白名单过窄（如缺少 `test/index.js`）时也无法一键扩权。
3. **多轮连续对话丢失上下文**：每次 `continueWorkItem` 都重新拉起一个全新 Codex 进程，不复用上一轮 `thread_id`，也不把上一轮 Codex 提过的问题传给下一轮；用户简短回复「选 A」时新进程完全看不懂。

---

## 2. 核心架构：单一权威通道 + 复用既有 `WAITING_USER` 基础设施

### 2.1 用 `codex app-server --listen stdio://` 取代 `codex exec`

TSAgent 已经在 [codex_quota.py](../../agent/service/codex_quota.py) 中稳定使用 `codex app-server --listen stdio://` 查询模型与额度。经实测该版本 `app-server` 原生提供完整的双向 JSON-RPC 协议：

| 方向 | 方法 | 作用 |
| --- | --- | --- |
| 客户端 → Codex | `thread/start`、`thread/resume` | 启动新线程或沿已有 `threadId` 续接上下文 |
| 客户端 → Codex | `turn/start`、`turn/interrupt` | 发起本轮执行 / 响应用户暂停优雅中止 |
| Codex → 客户端（ServerRequest，阻塞等回复） | `item/tool/requestUserInput` | Codex 发起结构化提问（含 `questions[{id, header, question, options[{label, description}], isOther, isSecret}]`） |
| Codex → 客户端（ServerRequest，阻塞等回复） | `item/commandExecution/requestApproval` | Codex 请求执行一条受限命令（含 `command`、`cwd`、`reason`、`networkApprovalContext`） |
| Codex → 客户端（ServerRequest，阻塞等回复） | `item/fileChange/requestApproval` | Codex 请求写入受限文件（含 `grantRoot`、`reason`） |
| Codex → 客户端（ServerRequest，阻塞等回复） | `item/permissions/requestApproval` | Codex 请求扩展权限（网络 / 路径权限） |
| Codex → 客户端（ServerNotification） | `item/started`、`item/completed`、`item/agentMessage/delta`、`turn/completed` | 实时里程碑、命令与输出流，复用现有 `codex_event` 渲染 |

> **单一路径原则**：迁移完成后移除 `codex exec` 执行路径，仅保留 `codex app-server` 一套执行通道，避免双通道长期维护成本。

### 2.2 零新状态机：直接复用 `run_approvals` + `WAITING_USER`

[service.py](../../agent/service/service.py#L4820-L4955) 已经拥有完整的持久化等待与恢复机制：
- 写入 `run_approvals`（幂等、`PENDING → APPROVED / DENIED / EXPIRED`）；
- 原子切换 Run 状态到 `WAITING_USER`（前端映射为 `blocked`）并落盘 `run_waiting_user` 与 `approval.requested` 事件；
- `SunWorkspace`（Chat 下 `Work` 标签待处理角标）、`PendingPanel`、`WorkItemList`、`workItemStatus.ts` 均已天然识别 `WAITING_USER` / `blocked`；
- 收到 `decide_approval` 后唤醒 `asyncio.Event`，切换回 `RUNNING` 并落盘 `run_resumed` 与 `approval.decided`。

因此只需给 `run_approvals` 和 `DecideApprovalRequest` 补一个可选的**结构化回复载荷 `response`**（JSON 字典，默认 `{}`），即可同时承载「命令/权限审批」与「结构化问答回答」。

```mermaid
sequenceDiagram
    participant U as "用户（Work 界面）"
    participant S as "TSAgent Service + SQLite"
    participant C as "codex app-server（隔离工作树）"

    S->>C: "initialize -> thread/start 或 thread/resume -> turn/start"
    C-->>S: "item/started & item/completed（实时落盘 codex_event）"
    alt "Codex 提问或请求授权"
        C->>S: "ServerRequest: requestUserInput 或 *requestApproval (id=req_id)"
        S->>S: "写 run_approvals(PENDING) + Run 状态切 WAITING_USER"
        S-->>U: "界面就地弹出问答卡 / 审批卡（Chat 下 Work 标签角标 +1）"
        U->>S: "decide_approval(decision, response={answers 或 mode})"
        S->>S: "原子落盘决定 + Run 状态切回 RUNNING"
        S->>C: "JSON-RPC Response (id=req_id, result={answers / decision})"
        C-->>S: "同一 turn 内继续执行直到 turn/completed"
    end
    S->>S: "校验作用域 -> 候选提交 -> 可选独立核验 -> 交付"
```

---

## 3. 详细模块设计

### 3.1 存储与 Wire 契约扩展（最小增量）

1. **`agent/runtime_store/sqlite.py`**
   - `run_approvals` 表幂等迁移增加 `response_json TEXT NOT NULL DEFAULT '{}'`。
   - `decide_approval(..., response_json: str = "{}")`：原子写入 `status`、`decided_by`、`decided_at` 与 `response_json`；同决定+同载荷重放幂等返回，冲突仍抛 `StoreErrorCode` 冲突错误。
   - `ApprovalRecord` 增加 `response_json: str = "{}"`。
2. **`agent/service/contracts.py`**
   - `DecideApprovalRequest` 增加可选字段 `response: Mapping[str, JSONValue] | None = None`（校验为 dict 且序列化后 ≤ 32KB；不传时为 `None`，完全兼容现有调用方）。
   - `ApprovalSummary` 增加 `response: Mapping[str, JSONValue] = field(default_factory=dict)`。
   - 运行 `.venv/bin/python scripts/gen_wire_types.py` 同步 `apps/desktop/src/service/wire.generated.ts`，并同步更新 `apps/desktop/src/types/service.ts`、`localAgentServiceClient.ts`、`mockAgentService.ts`。

### 3.2 审批门禁抽象复用（`agent/service/service.py`）

- 将 `AgentService` 现有的 `request_approval`（L4820）抽离出一个直接接收 `(view: DurableRuntimeStoreView, cancellation: CancellationView, ...)` 的内部方法 `_await_user_approval(...)`：
  - 原 `request_approval(run_context, ...)` 直接委托给它（零行为变化）；
  - `_run_work_item` 将绑定好的回调 `await_interaction(approval_id, action, scope, params, risk_level) -> ApprovalRecord` 注入 `execute_work_item` / `_codex`；
  - 等待期间每 0.5 秒轮询 SQLite 并检查 `cancellation.raise_if_requested(...)`：用户点「暂停/停止」时立即中止等待，向 `codex app-server` 发 `turn/interrupt` 并退出保存草稿。

### 3.3 Codex App-Server 双向执行器（`agent/service/codex_work_item.py`）

#### 1. 权限策略与沙箱映射（按现有设置，不增加多余开关）

| 设置「允许 Codex 联网、安装依赖及本地浏览器自测」 | `thread/start` 参数 | 实际体验 |
| --- | --- | --- |
| **开启（默认）** | `sandbox: "danger-full-access"`，`approvalPolicy: "never"` | 日常命令零弹窗不打扰；**但 `item/tool/requestUserInput` 提问与 `item/permissions/requestApproval` 仍可实时暂停等你回答** |
| **关闭（谨慎沙箱）** | `sandbox: "workspace-write"`，`approvalPolicy: "on-request"` | 工作树内修改自动放行；一旦需要联网、装包或沙箱外命令，自动弹出实时审批卡，不再静默报 `Operation not permitted` |

> **安全边界零退化**：`codex app-server` 子进程依旧清空全部 6 项云端 API Key（`EMPTY_API_KEYS`）、`cwd` 严格锁定在隔离工作树 `edit`、不向提示词或环境变量暴露 `repository_root`、候选提交前 `_stage_changes` 依旧强校验 `allowed_paths` / `.env` / 密钥 / 符号链接 / 托管 `SKILL.md`。

#### 2. 四类 `ServerRequest` 到 TSAgent 交互卡的精确映射

| Codex `ServerRequest.method` | 写入 `run_approvals.action` | `params` 脱敏字段 | 前端回复映射回 Codex `result` |
| --- | --- | --- | --- |
| `item/tool/requestUserInput` | `codex.user_input` | `questions`（`id`, `header`, `question`, `options`, `isOther`, `isSecret`） | `decision="approve"` → `{"answers": response["answers"]}`；`decision="deny"` → `{"answers": {}}` 并发 `turn/interrupt` |
| `item/commandExecution/requestApproval` | `codex.command` | `command`, `cwd`, `reason`, `network` | `approve` + `mode="session"` → `{"decision": "acceptForSession"}`；`approve` → `{"decision": "accept"}`；`deny` + `mode="cancel"` → `{"decision": "cancel"}`；`deny` → `{"decision": "decline"}` |
| `item/fileChange/requestApproval` | `codex.file_change` | `grantRoot`, `reason` | 同上（`accept` / `acceptForSession` / `decline` / `cancel`） |
| `item/permissions/requestApproval` | `codex.permissions` | `permissions`, `cwd`, `reason` | `approve` → `{"permissions": params["permissions"], "scope": response.get("scope", "turn")}`；`deny` → `{"permissions": {}}` |

- 所有 `params` 落库前经 `redact_sensitive_text` 脱敏；若某题标了 `isSecret: true`，**前端密码框输入、回答不写入普通事件日志**，仅透传给当前 `codex app-server` 并落库脱敏标记。
- **单请求超时隔离**：等待用户回答/审批期间**不计入** `CODEX_TIMEOUT_SECONDS`（30 分钟纯执行限时），避免用户离开 10 分钟回来发现任务白白超时；同时后台租约心跳正常续期，不被僵尸回收误杀。

#### 3. 通知事件投影兼容
- 将 `app-server` 的 `ServerNotification`（`item/started`、`item/completed`、`turn/completed`、`turn/failed`）统一投影为现有 `codex_event` 结构写入 `run_events`，`WorkItemResult.tsx` 的时间线、命令折叠、失败计数和进度渲染**无需重写**。

#### 4. 纯文本提问兜底 + `threadId` 真正续接
1. **记录 `codex_thread_id`**：`thread/start` 返回 `thread.id` 后立即写入 `work_item_progress["codex_thread_id"]`。
2. **连续工作流续接线程（`continueWorkItem`）**：
   - 当上一轮存在 `codex_thread_id`，且模型、推理强度、外部权限设置与工作树血缘一致时，优先调用 `thread/resume(threadId=...)` + `turn/start(input=[用户新指令])`；
   - 若 `thread/resume` 返回线程不可用（如跨机切换、历史会话被清理或模型变更），**自动退回 `thread/start`**，并把上一轮 Codex 最终答复摘要（脱敏限 1,500 字符）拼在用户新指令前，确保用户回「选 A」始终能被听懂。
3. **纯文本提问不再标成红色失败**：
   - 若 Codex 在 `turn/completed` 正常结束、输出了非空回复 `answer`，但工作树没有任何新改动：
     - 不再抛出 `WORK_ITEM_NO_CHANGES` 导致整轮标红失败；
     - 改为记录 `stage = "awaiting_reply"`（保留 `codex_thread_id` 与草稿提交），以温和提示状态结束本轮：「Codex 需要你的进一步说明，暂未修改文件。请在下方输入框直接回复继续。」
     - （注：若 Codex 连文字都没输出或异常退出，仍按失败处理。）
4. **旧事项窄白名单一键扩权**：
   - 当某事项 `allowed_paths != (".",)` 且命中 `awaiting_reply` 或 `WORK_ITEM_SCOPE_VIOLATION` 时，在界面提示旁提供一键动作「允许修改整个项目（`.`）并继续」（调用 `confirmWorkItem` 将 `allowedPaths` 更新为 `["."]` 后继续当前工作树），彻底解决旧事项反复卡单个路径的问题。

---

### 3.4 前端交互卡片设计（`apps/desktop/src/workspaces/sun/WorkItems.tsx`）

在 `WorkItemPage` 当前活跃轮次卡片内，当 `active?.status === "blocked"` 时，通过现有 `service.listApprovals({ sessionId: item.sessionId, runId: active.runId, status: "pending" })` 读取待处理请求，就地渲染一张清晰的交互卡（样式直接复用 `Confirmation` 的 `wi-work-card` / `wi-questions`）：

1. **Codex 提问卡（`action === "codex.user_input"`）**
   - 展示每题的 `header` + `question`；
   - 有 `options` 时渲染单选卡片（显示 `label` + `description`），若 `isOther` 或无选项则提供自由输入框（`isSecret` 用 `type="password"`）；
   - 按钮：**`[提交回答并继续]`**（调用 `decideApproval(approve, response={answers})`）与 **`[终止本轮]`**（调用 `decideApproval(deny)`）。
2. **Codex 授权审批卡（`action` 为 `codex.command` / `codex.file_change` / `codex.permissions`）**
   - 展示操作类型、脱敏后的命令或目标路径、原因；
   - 按钮：**`[仅本次允许]`**（`approve`, `mode: "once"`）、**`[本轮同类都允许]`**（`approve`, `mode: "session"`）、**`[拒绝并让 Codex 换方案]`**（`deny`, `mode: "decline"`）、**`[终止本轮]`**（`deny`, `mode: "cancel"`）。
3. **跨标签与切回提示（零新增接口）**
   - 因为走的是 `WAITING_USER` + `run_approvals`，用户切到 Chat 时 `Work` 标签角标与 `PendingPanel` 会**自动高亮提示「有等待回答/审批的事项」**，点击即可直达对应交互卡。
4. **纯文本等待回复态（`stage === "awaiting_reply"`）**
   - 交付卡以中性提示态显示 Codex 的问题（不显示红色失败叉号），并自动把焦点/视觉引导到底部 `ContinueWork` 输入框；若当前事项仍使用旧版窄路径白名单，附带一个「允许整个项目（`.`）并继续」按钮。

---

## 4. 异常与边界处理

| 场景 | 处理方式 |
| --- | --- |
| 用户在等待回答期间点击「暂停 / 停止」 | `stop_work_item` 触发取消 → 等待循环立刻唤醒 → 标记 approval 为 `EXPIRED` → 向 `codex app-server` 发 `turn/interrupt` 并退出保存草稿 |
| 后端或机器在 `WAITING_USER` 期间重启/断电 | 下次查询触发既有 `converge_orphaned_runs` → 清理失效 `PENDING` 审批并标为中断，保留 `codex_thread_id` 与工作树草稿，用户可点「继续」沿原线程恢复 |
| `codex app-server` 进程意外崩溃或返回协议错误 | 关闭管道、捕获 `stderr` 脱敏摘要，按 `CODEX_FAILED` / `CODEX_PROTOCOL_ERROR` 快速失败并保留草稿 |
| 重复点击「提交回答」或网络重试 | `decide_approval` 按 `(tenant, run, approval_id)` 幂等，UI 提交期间禁用卡片按钮 |
| 未知的 `ServerRequest.method` | 不静默吞掉也不卡死进程：返回 JSON-RPC error `-32601 Method not found` 并记录脱敏事件 |

---

## 5. 推荐分两批实施与离线验收

| 批次 | 范围 | 验收标准（全离线，零真实 Codex / 云端额度） |
| --- | --- | --- |
| **Batch 1（后端协议 + 审批持久化 + 线程续接）** | `sqlite.py`（`response_json`）、`contracts.py` + `wire.generated.ts`、`service.py`（`_await_user_approval` + `decide_approval` 载荷）、`codex_work_item.py`（迁移到 `codex app-server`、4 类 `ServerRequest` 桥接、`thread/resume` 续接、纯文本 `awaiting_reply` 态） | 用可编程模拟 `codex app-server` 脚本覆盖：① `requestUserInput` 暂停进 `WAITING_USER` → `decide_approval` 带答案唤醒继续并产出通过候选；② `commandExecution/requestApproval` 覆盖 `accept` / `acceptForSession` / `decline` / `cancel`；③ 等待期间 `stop_work_item` 干净取消；④ `continueWorkItem` 复用 `threadId` 并在 `thread/resume` 失败时退回带摘要的新线程；⑤ 纯文本无改动提问进 `awaiting_reply` 不报红错；⑥ 6 项云端 Key 清空与宿主库零写入；⑦ `pytest` + `mypy` + `gen_wire_types.py` 零漂移 |
| **Batch 2（桌面交互卡 + 窄路径一键扩权）** | `localAgentServiceClient.ts`、`mockAgentService.ts`、`types/service.ts`、`WorkItems.tsx`（问答卡、命令/权限审批卡、`awaiting_reply` 引导、窄路径扩权快捷按钮）、`i18n.ts` | Vitest DOM 回归覆盖：① `blocked` + `codex.user_input` 渲染选项、自定义输入与密码输入，提交后传正确 `answers` 并恢复运行；② `codex.command` / `codex.permissions` 四个决策按钮传递正确 `decision`/`mode`；③ 切到 Chat 时 `Work` 角标显示待处理数；④ `awaiting_reply` 不标红错并支持窄路径扩权；⑤ `tsc` + 全量 Vitest 通过 |

### 真实环境联调验收（上线前手动跑一次）
1. **真机提问闭环**：新建隔离 Work 任务，发一条故意留有二选一分歧的需求，确认 Codex 触发交互卡或纯文本回复后，在界面直接点选项 / 回「选 A」能沿同一 `threadId` 顺畅改完代码。
2. **真机沙箱审批闭环**：临时关闭设置中的「允许 Codex 联网、安装依赖及本地浏览器自测」，让 Codex 跑一条需联网或装包的命令，确认界面弹出命令审批卡，点「仅本次允许」后继续执行成功。
