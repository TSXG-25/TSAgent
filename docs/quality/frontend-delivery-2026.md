# 前端体验优化交付档案

依据 `TSAgent 前端体验优化计划`（用户指令，2026）执行。每批一个独立提交，记录范围、证据与剩余外部验证。离线测试不等同于真实环境验收。

> **范围说明（2026-11 补充）**：本档案中各 FE 批次的「已交付/审核项关闭」仅指当时列出的体验优化条目（状态真实性、消息渲染、审批共享、i18n、假状态清除）在调用链审核 + 离线测试下闭环，**不代表九个工作台的业务功能闭环已被验收**。九台的功能链路修复以 WS-01…WS-12 工单为准，其交付状态记录在本档案末节「九工作台修复批次」。


## FE-01 — 操作真实性、中英切换、输入体验 · 已交付

### 范围

- **假权限移除**：`AgentComposer` 的 `Read-only/Ask/Smart/Plan/Bypass` 选择器整体删除（UI + localStorage `tsagent:permission` + `.ac-perm*` 样式）；其位置改由真实审批状态占据——`activeRun.status === "blocked"` 时显示「等待审批」脉冲 chip（`.ac-approval`），否则不渲染。本地偏好不再冒充执行权限。
- **状态一致**：`statusLabels`/`stageLabels` 常量改为 `statusLabel()`/`stageLabel()` 本地化函数（`ui.tsx`）；Sun 会话列表由 `latestStatus.toUpperCase()` 改为 `tk("status.*")` 字典查找（class 用原始值，显示本地化）；`blocked`/`cancelling`/`cancelled`/`failed` 在徽章、会话行、执行面板使用同一词表。Composer 中 `cancelling` 状态的停止按钮禁用并标注「正在取消」。
- **输入统一**：Enter 发送、Shift+Enter 换行；`compositionstart/end` + `nativeEvent.isComposing` 双路径保证 IME 组合态不触发发送（`AgentComposer`、`GlobalChat` 一致）；`busy` 受理前禁止重复提交；提交失败时草稿不动、显示本地化摘要 + 原始错误。
- **草稿契约**：新增 `src/app/draftStore.ts`——`draftKey(tenantId, sessionId, target)` 键控，`{text, files}` 存 sessionStorage；同键实例经监听器同步；`clearDraft` 仅在请求受理成功后调用。`AgentComposer`（按 `planet ?? "sun"`）、`GlobalChat`（按 `delegateTo || "sun"`）、App 级 `requestDraft`（即 sun 键 → MissionControl 新建任务输入、GlobalChat 直发、Sun Composer 天然共享同一草稿）。
- **i18n**：新增 `src/app/i18n.ts`——`zh`/`en` 字典、`getLang()`（localStorage `tsagent:lang` 优先，否则 `navigator.language` 以 zh 开头判中文，其余英文）、`useLang()`（useSyncExternalStore）、`t()`（含 `{param}` 插值）与 `tk()`（缺键返回 undefined）。`GlobalSettings` 新增「界面 → 界面语言」选择。已覆盖：状态/阶段词表、Composer、GlobalChat、Sun 会话栏/审批条/执行面板/页脚、OmniLanding、设置页主标签、服务错误横幅（本地化摘要 + `code: message` 原始详情）。用户内容、模型输出、文件名保持原文。

### 证据

- `tests/frontendDraftI18n.test.ts`（新增 6 项）：键域隔离、sessionStorage 持久化、clearDraft 受理清空、目标隔离、系统语言默认与持久化、插值与未知码回退。
- `npm test`：typecheck（src + tests）+ 12 个测试文件全绿（84 项断言级 subtest）。
- `test:orbits`、`test:scenes`：未受影响（未改场景/合同）。

### 未覆盖（后续批次/外部验证）

- 其余九个工作台的正文文案 i18n → 随 FE-05 工作台整合批次推进。
- `SYSTEM ONLINE` 固定文案移除 → FE-05「移除不能反映真实状态的文案」条目。
- 浏览器/WebView 输入法、键盘、语言切换的实际操作 → 需真实环境验收。
- Mock 环境下 `draftStore` 行为已测，HTTP/Tauri 宿主为同一代码路径。

## FE-02 — 统一消息阅读与执行反馈 · 已交付

### 范围

- **共享 Markdown**：`MarkdownText` 升级为共享渲染器（原已支持标题/GFM 表格/链接/列表/围栏代码）——新增 `highlightCode` 轻量 token 高亮（注释/字符串/数字/共享关键字集，非逐语言语法）与 `MdCodeBlock` 复制按钮（copied 反馈 1.4s）。全部经 React 文本节点渲染，模型输出中的 HTML 永不执行（有回归）。复用点：Sun 请求/流式/终态输出、GlobalChat 消息与输出、Venus `.md` 预览（`.txt` 仍纯文本）。
- **滚动跟随**：新增 `useScrollFollow(viewKey)`——距底 ≤80px 才跟随新内容；向上阅读保持位置并显示「有新内容 · 回到底部」pill；`viewKey` 切换时按 Run 保存/恢复 scrollTop。接入 Sun `omni-thread3`（键 = `viewRun.runId`）与 GlobalChat `chat-thread`（键 = `activeRun.runId`）。
- **任务顶部条**：Sun 线程顶部 `.task-head3` 显示 StatusBadge + runId + 当前运行中的工作流阶段（`wfSteps` 中 `running` 项的真实名）+ 耗时（createdAt → output/最新事件/now，无虚构百分比）+ `blocked` 时待处理审批数。
- **ThinkingChain 保留并强化**：完成阶段默认折叠；live/含失败/含待审批行的 seg 保持展开（`attention` 标记）；`task_started` 工具调用按 `p.tool` 归类为文件 📄/搜索 🔍/命令 ⌨ 卡片，未知工具 `other` 原样显示（无假 diff）；`run_failed` 行带 attention 样式，链尾在 `canResume` 时给出真实 `resumeRun` 恢复按钮（resume 是 Service 同 Run 操作，非"重跑"包装）。
- **GlobalChat**：消息与输出改 `MarkdownText` 渲染；保留纯文本原貌（代码块仍 `<pre>` 等宽）。

### 证据

- `tests/frontendMarkdown.test.ts`（5 项）：token 分类、HTML 不执行（`<script>`/`<b>` 原样成文本）、代码块组件存在、GFM 表格、`toolKind` 归类含 other。
- `npm test`：89 项 subtest 全绿（含 FE-01 的 6 项）。
- `test:orbits` / `test:scenes` / `npm run build`：通过。

### 未覆盖（外部验证）

- 滚动跟随/恢复、`MdCodeBlock` 复制、sticky pill 的实际布局与手感 → 浏览器/WebView 实测。
- `useScrollFollow` 依赖 DOM 测量，Node 回归无法覆盖 → 已有同键草稿测试模式证明 store 正确，滚动属 UI 实测项。

## FE-04A — 嵌入链路验证 · 前置已满足，待嵌入实测

- `code-server` 已安装并经 `brew services` 启动：`127.0.0.1:8080` 监听正常（302 → 登录页，password auth）。嵌入可用性本身不再是环境问题。
- Tauri 宿主：`ide_start`/`ide_status`/`ide_stop` 已接入（FE-04B，本轮）——隔离 standalone 实例（独立 `--user-data-dir`/`--extensions-dir`）、stdout 端口行作就绪信号（15s 超时）、绑定目录变更即重启、`ide_stop`/应用退出时 kill+reap；CSP 放行 `frame-src`/`connect-src http://127.0.0.1:*`；Mars 编辑区提供 IDE toggle + iframe `?folder=<ws>`，会话/目录变更与离页自动停止。brew 常驻实例仍不是托管实例。
- **独立实例探针（本机已验证）**：`code-server --bind-addr 127.0.0.1:0 --auth none <workspace>` 可启动——监听端口打印在 stdout（host 可解析）、`/healthz` 返回 `{"status":"alive"}` 可作就绪探针、`?folder=<path>` 直达 workspace 返回 200、`--auth none` 覆盖 config.yaml 的 password。注意共享 `user-data-dir`（`~/.local/share/code-server`），托管实例如需隔离应另传 `--user-data-dir`。
- **剩余验证项（真实环境，未执行）**：Tauri 应用内实际启停、WebView 加载、终端、快捷键/剪贴板、退出生命周期——host 命令与嵌入 UI 已实现但未在真实 WebView 验收。

## FE-03 — 审批、产物与可发现性 · 已交付

### 范围

- **单一审批状态**：新增 `src/app/approvals.ts`——按 `tenantId:sessionId` 一份轮询存储（8s）+ 一个 `decideSessionApproval` 入口。TaskTray 与 Sun 内联审批卡片共享同一状态与操作路径，原有各自身份的重复维护删除。TaskTray 审批卡与任务卡均可跳转所属 Run（`ctx.openRun`）。
- **审批卡片**：当前任务内每条 pending 审批一张卡（原先仅显示首条），含动作、目标范围、风险等级与参数详情；decide 失败留在原卡片（`apprErr`/`cardError`），成功才清除。TaskTray 同构。
- **产物交付**：完成/失败/取消后的任务均显示 artifacts（原条件已覆盖 terminal 态，保留）；每项含名称、类型、验证状态（`a.status` 原样）+ 三个真实操作——预览走 `readArtifact` 合同（含 stale/missing/unsupported 提示）、「复制引用」复制 opaque `artifactId`、仅 `a.path` 存在时提供「在访达中显示」（复用 `revealPath`，不拼接本地路径）。移除原无操作的假「预览 · Forge」文本。
- **可发现性**：PlanetSwitcher 增加关键词搜索（id/name/workspace/desc/mvp 命中）+ 最近访问组（localStorage 前 4 项），保留星图项与 ⌘0–9；`@`/`/` 菜单维持只列真实星球目标、选择仅预填不发送；附件 chip 增加类型后缀。
- **会话列表**：沿用 `titleOf` 标题推导 + 相对时间 + 本地化状态标签；搜索仍为已加载会话客户端过滤（无新增后端搜索）。

### 证据

- `tests/frontendApprovals.test.ts`（2 项）：同会话双订阅者收到同一存储的同步发射；decide 经 Mock service 写回后共享状态刷新。
- `npm test`：91 项 subtest 全绿；`test:orbits`/`test:scenes`/`npm run build` 通过。

### 未覆盖（外部验证）

- TaskTray/审批卡/产物预览/Switcher 搜索的真实交互与布局 → 浏览器实测。
- `readArtifact`/`revealPath` 在 HTTP/Tauri 宿主下的实际行为已沿用既有合同，未改 wire。

## FE-05 — 工作台内容与视觉整合 · 已交付

### 范围

- **去除假状态**：移除全部 10 处固定 `● ONLINE`/`● SYSTEM ONLINE`（earth/jupiter/mars/mercury/neptune/pluto/saturn/sun/uranus/venus），保留真实计数；`.sys-ok` 样式不再被任何工作台引用。
- **Mercury**：搜索结果来源 URL 恢复真实导航（`target="_blank" rel="noreferrer"`），原先 `preventDefault` 使来源链接是死链。
- **Earth**：裁决表单上方新增「已提交参数（被评价 Run）」与「当前滑块」两行——前者由 `parseRunParams(activeRun.request)` 反解（单一事实源，A23 修正的同一口径），后者为当前滑块值；两组参数的可区分性可视化。
- **Jupiter**：forget 成功后显示反馈文案并清除失效选中项；选中 artifact 时提供「预览」按钮走 `readArtifact`（sessionId/runId/artifactId 取自记录自身），切换选中项时清空预览。
- **Saturn**：任务详情新增「下次触发」（`nextFireAt`）与「最近执行」（`lastRunId` → 刷新并跳转所属 Run）；暂停态沿用 `chron-card.paused` 真实状态类。
- **Uranus**：节点执行状态的 `runId` 改为可点击链接——`refreshRun`（使用 step 自带的 `sessionId`，支持跨会话子 Run）后 `openRun`；`SKIPPED`/`FAILED_*` 状态文本照旧原样显示（合同即失败/跳过原因）。
- **Neptune**：画布底部新增产物元信息行（`kind`·`size` + Run 跳转链接）；空态/二进制提示本地化。
- **Pluto**：已裁决母题显示「已收录进记忆」+ `resolutionRunId` 跳转链接（收录证据）。
- **弹层行为**：Sun 三类弹层（文件夹浏览/工作区编辑/通用对话框）统一 Escape 关闭 + 关闭后焦点还原到触发控件（原先仅 mask 点击/输入框内 Escape）。
- **可访问性**：新增 `.ven-link`（按钮式链接，`:focus-visible` 有焦点环）；新交互均为原生 button。

### 审核修正（170f21e…3209b2 代码核对，五项；横跨 FE-01/03/05 缺口）

- **[P1] 跨会话 Run 导航**：`openRun(runId, sessionId?)` 收拢为单一入口——`refreshRun` 加载目标 → `selectSession` 切到所属会话 → `selectRun` → 导航。原先仅 `selectRun`+路由，不加载、不切会话，且 App 闭包中的旧 `runs` 列表会挡住首载 Run；Pluto 历史证据链接甚至未先加载。Uranus/Saturn/Jupiter/Neptune/Pluto/TaskTray 全部走同一入口。
- **[P1] GlobalChat 附件丢失**：委派分支传 `draft.files`（`contextRefs`），直发分支 `createRun` 传 `contextRefs: requestDraftState.files`；原先附件在共享草稿中存在却从不进入请求，成功后还被一并清空。
- **[P2] 在途输入被吞**：新增 `clearDraftIfUnchanged(key, submitted)`——仅当存储草稿仍等于提交快照时清除；提交等待期间输入的新内容（含共享草稿另一输入框）保留。AgentComposer/GlobalChat/createRun 三处统一。
- **[P2] Jupiter 预览串扰**：`previewFor` ref 绑定请求归属，响应提交前校验仍是当前选中项；选中变化作废在途请求（覆盖成功与失败两条回调）。
- **[P2] 中英切换**：App 根 `useLang()` 订阅——语言变更即整树重渲染（原先仅 GlobalSettings 订阅，其余组件靠偶遇状态更新零散切换）。九个工作台正文文案接入字典：Mercury/Saturn/Uranus/Earth/Jupiter/Mars/Neptune/Pluto/Venus 的标题、按钮、空态、提示、placeholder、prompt/confirm；领域术语（参数名、字段名、Run/ID）与状态计数保留原文。Neptune 页签由中文键改为 id 键 + `TABS` 映射。

### 审核修正·第二轮（两项）

- **[P2] Pluto 证据链接缺所属会话**：`list_motifs` 按 tenant 返回（母题跨会话共享），`resolutionRunId` 可能属于其它会话，调用方拿不到所属 session → `refreshRun` 用当前会话查 → `RUN_NOT_FOUND`。合同补齐：`MotifSummary.resolution_session_id`——由 `_motif_summary` 经 `get_run_head(resolution_run_id)` 投影（Run 记录是所属会话的单一事实源，无需新增存储列），Python 合同/`to_dict`/wire/TS `mapMotif`/Pluto `openRun` 全链路接通。
- **[P2] Jupiter 预览对象身份失效**：同一产物连续两次请求（A₁→B→A₂）使 `previewFor.current === a` 恒真，迟到的 A₁ 覆盖 A₂。改为 `createPreviewGate()` 单调序号——每次请求 mint 一个 token，响应提交时仍是最新才落盘；选中变化 `invalidate()`。复现逆序回归（A₂ 先回、A₁ 后回 → 只有 A₂ 落盘）。

### 证据

- `npm run typecheck` 通过；`npm test` 95 项 subtest 全绿。
- 新增回归：`frontendDraftI18n` 延迟 Promise 用例（在途输入不被清除 + 未变草稿正常清除）；`runController` 跨会话用例（`refreshRun` 带 sessionId 加载 foreign run → `selectRun` 接受；加载前 `selectRun` 拒绝）；`workspaceCapability` 预览闸门逆序响应用例；`test_desktop_sidecar` 母题跨会话投影用例（证据 Run 在 s-a、调用方在 s-b → `resolution_session_id == "s-a"`）。
- `test:orbits`/`test:scenes`/`npm run build` 通过；Python 全量 941 passed / 0 failed（合同变更全回归）。

### 未覆盖（外部验证）

- 十个工作台在浏览器/WebView 的实际布局、焦点可见性、Escape 交互与 zh/en 切换覆盖 → 浏览器实测。
- Mercury `target="_blank"` 在 Tauri WKWebView 下打开外部浏览器的行为 → macOS 实测。
- Mars 工作台维持现有 textarea 编辑器（FE-04 未进行，见阻塞记录）。

---

## 九工作台修复批次 WS-01…WS-12（2026-11，基线 98e2f6d8 → d753cddb）

> 本节由已删除的 `workstation-repair-plan-2026-11-14.md` 交付状态一节原样并入。工单原始定义需要回看时，从提交 `f56039119` 取出原计划。共享当前会话的产品口径已由 `workstation-independence-plan-2026-11-15.md` 取代。

离线验证口径：Desktop `npm test`（typecheck + 全部 subtest）、`test:orbits`、`test:scenes`、`npm run build` 全部通过；Python 相关回归 `test_desktop_sidecar.py` + `test_desktop_local_protocol.py` 56 项通过（屏蔽 Provider key、强制 Ollama）。浏览器/Tauri/provider/真实 ffmpeg 验收均未执行，见末节。

| 工单 | 状态 | 交付要点 | 主要改动入口 | 测试证据 |
|---|---|---|---|---|
| WS-01 | ✅ 已交付 `c1f3b378` | 并行接纳（每次提交独立 Run）；originPlanet/taskId 上 wire；普通提交与显式委派分离；九台共享 WorkspaceTasks，按 tenant:session:planet 选 Run | `runController.ts`、`delegate.ts`、`workspaceSelection.ts`、`WorkspaceTasks.tsx`、`service.py`/projector | `ws01Admission.test.ts` 6 项；`test_task_entity` 7 项；wire fixture 回归 |
| WS-02 | ✅ 已交付 `6e61c15c` | 接纳时确定 workspace root；未绑定会话注册默认 workspace；进程根解析路径登记为可见绑定；⚠️ SESSION_RUN_ACTIVE 不再拒绝活跃兄弟（per-run fencing 保留） | `service.py`、`context_factory.py` | sidecar/workspace 相关套件 29+71 项；e2e 断言已改为并行接纳 |
| WS-03 | ✅ 已交付 `d753cddb`+`d6584f93` | `selectSession` 触发 `controller.reload()`：停止旧会话轮询并按 listRuns 重建目录；目录提交带批次代次闸门，在途旧响应不能覆盖新会话目录；选中对象按 id 从最新列表派生；读失败可见 | `runController.ts`、`App.tsx`、各工作台 effect | controller 既有回归 + 全量 subtest |
| WS-04 Mercury | ✅ 已交付 `d753cddb` | 切会话清空 panes/query/steps；addPane 从最近一次 sources 填入而非空槽；旧响应序号保护保留 | `searchSession.ts`、`MercuryWorkspace.tsx` | `mercurySearch.test.ts` 既有逆序回归保持通过 |
| WS-05 Venus | ✅ 已交付 `d753cddb` | 文稿仅取本台本会话任务产物；详情绑定生产 Run/session；style/preset 按 tenant:session 持久化并在切会话时正确重载；contextPrefix 携带文稿 artifact+run 引用 | `VenusWorkspace.tsx` | `workspaceCapability.test.ts`（venus 用例） |
| WS-06 Earth | ✅ 已交付 `d753cddb` | 本台实验 Run 选择（WorkspaceTasks + useWorkspaceCurrentRun）；裁决参数取所选 Run 的请求快照；评估按 session 键刷新，错误可见 | `EarthWorkspace.tsx` | `earthEvalForm.test.ts` 7 项 |
| WS-07 Mars | ✅ 已交付 `d753cddb`+`d6584f93` | 文件列表按 session 刷新且响应按活读会话身份闸门；受控多行编辑器；文档会话持久态与挂载订阅分离，缓存按会话选择，离页草稿不丢且重进后通知不投死订阅；未实现模式禁用并标注 | `MarsWorkspace.tsx`、`documentSession.ts` | `documentSession.test.ts` 4 项 |
| WS-08 Jupiter | ✅ 已交付 `d753cddb` | 三个 tab 显式标注范围（会话 scope / 全局检索 / 会话历史）；切会话清空选中与历史；facts 读取失败可见；forget 用记录自身 scope；预览序号闸门 | `JupiterWorkspace.tsx`、`jupiterAccess.ts` | `workspaceCapability.test.ts`（gate 逆序回归） |
| WS-09 Saturn | ✅ 已交付 `d753cddb` | 选中存 scheduleId，详情从最新列表派生；暂停/恢复作用于所选 schedule；结构化表单=计划、Composer=即时任务（不再混淆）；lastRunId 跳转统一入口 | `SaturnWorkspace.tsx` | 全量 subtest |
| WS-10 Uranus | ✅ 已交付 `d753cddb`+`d6584f93`+`fb40312a` | Dify 风格 DAG 画布：已保存图可重开编辑（含坐标/未知字段往返）、按节点选 Profile 与目标台、执行状态按 nodeId 叠加画布、`{artifacts:<node_id>}` 显式上游产物引用；持久化 `graph_executions`/`graph_execution_nodes` 执行→节点→Run/session 关联可重启后查询，节点状态由 Run head 投影，支持 SKIPPED/INTERRUPTED；父 Run 用本台选中而非全局 activeRun | `UranusWorkspace.tsx`、`UranusCanvas.tsx`、`graphModel.ts` | `uranusGraphModel.test.ts` + 全量 subtest |
| WS-11 Neptune | ✅ 已交付 `d753cddb`+`d6584f93` | 本台任务区；产物列表默认 `originPlanet==neptune` scope；委派携带 `artifact:` contextRef（对生产 Run 验证）；`read_artifact_preview` 守卫字节读（8MiB/mime 白名单/base64）；`.svg` 移出字节白名单、保留脱敏文本投影（修复内容绕开 redaction 外泄）；图片/视频/音频真实预览；CSP 增 media-src。**未覆盖**：mock 只回 unsupported；浏览器/Tauri 实际播放与真实 ffmpeg 生成属外部验收 | `service.py`、`workspace_service.py`、`contracts.py`、`NeptuneWorkspace.tsx`、dispatcher/protocol | `test_read_artifact_preview_serves_guarded_binary`（ok/unsupported/too_large） |
| WS-12 Pluto | ✅ 已交付 `d753cddb` | 证据从母题 assignedTaskId 的探索 Run 列表显式选择；汇报绑定所选证据 Run 的 run+session；移除误导性"自动"开关；跨会话 resolutionSessionId 链接保持 | `PlutoWorkspace.tsx` | `test_motif_summary_projects_resolution_session` 等 |

### 审核修正·第二轮（`d6584f93`）

第二轮代码调用链审查（离线探针复现三项）提出的 P1/P2 缺口，逐项修正：

| 问题 | 根因 | 修正 |
|---|---|---|
| [P1] 切会话后旧目录响应覆盖新会话 | `reload()` 停轮询但无批次代次，已发出的 listRuns 返回仍提交 | 目录提交按加载代次闸门，仅最新批次落盘；回归：B 完成后迟到的 A 响应被丢弃 |
| [P1] Composer 隐藏发送/跨台控制 | `runHere` 仍取全局 activeRun，只校验 session | 发送常驻独立入口；暂停/停止绑定本台 WorkspaceTasks 选中 Run |
| [P1] Mars 文档通知投死订阅 | 缓存的 `ForgeDocumentSession` 保留首次挂载回调；缓存键不含 session；列表闸门读闭包值 | 持久态与订阅者分离（订阅表按挂载注册）；缓存按 tenant:session；响应提交前活读会话身份 |
| [P1] 冷启动授权 shell 不可见 | `bootstrap_tools=False` 只预载 web，授权工具 schema 不装载 | 按已授予能力惰性装载对应工具 schema；子进程回归断言 COMMAND_EXECUTION → shell 可见 |
| [P1] `.svg` 字节预览绕开脱敏 | svg 在 mime 白名单内直接返回原始 base64 | `.svg` 移出白名单返回 unsupported，继续走 read_artifact 的 redaction 投影；探针断言合成 key 不经二进制路径外泄 |
| [P2] Uranus 无执行—节点—Run 持久关联 | lastSteps 仅保留 PENDING 接纳快照；handoff 扫描无 graph/执行/node 归属；子会话字符串推导不可靠 | `graph_executions`/`graph_execution_nodes` 表记录执行、节点、目标 Run/session 与终态；`get_graph_execution`/`list_graph_executions` 上 wire；UI 按执行记录刷新 |
| [P2] Neptune 产物混他台 | `runs.flatMap` 不按 originPlanet 过滤 | 默认列表只取本台 Run；跨台引用保留为显式操作 |

新增子进程离线验收：`test_sidecar_coldstart.py`（授权工具可见性）与 `test_subprocess_ws02_workspace_and_delegation_chain`（真实 sidecar stdio 上的 workspace 绑定、read/write、委派链）——即计划要求的"真实 Sidecar 子进程 + 假 Provider"项，不再归入外部验收。

### 审核修正·第三轮（`b81c6a3d`）

| 问题 | 根因 | 修正 |
|---|---|---|
| [P1] 旧 refreshRun 响应在 reload 后重混入目录 | catalogSeq 只闸目录批量，applySnapshot 不检查归属 | applySnapshot 仅当 snapshot.sessionId 等于当前身份才写目录/开轮询；跨会话刷新仍返回 view 供 openRun 读 sessionId，openRun 改为 reload 落定后再 selectRun |
| [P1] 图执行状态不投影 head，重启永久 RUNNING | get_graph_execution 直读存储行；驱动退出/崩溃无终态写入 | run 绑定节点读路径投影 run head；驱动退出/取消/异常标记未完节点 INTERRUPTED/FAILED；启动收敛（converge_orphaned_graph_execution_nodes）把孤儿 open 行标 INTERRUPTED |
| [P2] Uranus 执行详情响应串扰 + 不随会话刷新 | setExecution 无归属检查；effect 无 session 依赖 | {executionId, sessionId} token 闸门；切会话清空选中并重载列表；INTERRUPTED 计为终态停轮询 |
| [P2] 子进程测试缺假 Provider 工具执行链 | ws02 链只走文件 RPC，provider 允许不可用 | 新增 test_subprocess_fake_provider_agent_tool_chain：脚本化 Ollama /api/chat（意图 JSON + write_file tool_call + done 轮）驱动父子 Run 真实工具执行；工具结果轮 ≥2，产物落盘；并暴露一个真 bug——`llm.py` 流式分支引用未定义 `response`（usage 改从终态 chunk 取），该 bug 会崩所有带 event_bus 的 run |

### 审核修正·第四轮（`60032a1b`）

| 问题 | 根因 | 修正 |
|---|---|---|
| [P1] 启动收敛误伤其他存活实例 | 无条件把所有 open 节点标 INTERRUPTED，不区分驱动归属（多实例共享库合同） | 节点行携带 `driver_writer_id`；收敛仅当：无绑定 Run（有绑定的读路径投影 head）、driver writer 无未过期 worker 租约、同执行内无宽限期内更新的行。新增存活实例保护回归 + 探针场景 |
| [P2] 跨会话链接打不开分页外历史 Run | listRuns 只回最近页，目标不在页内时 selectRun 静默无效 | openRun 在 reload 后对明确目标再 refreshRun——归属闸门放行写入目录，不扩大分页；新增 page-boundary 回归 |
| 子进程测试非确定性 | `TSAGENT_LLM_TIMEOUT` 是无效变量名（真名 `TSAGENT_OLLAMA_TIMEOUT`），且未固定 OLLAMA_BASE_URL；本机 Ollama 存活时流式修复让真实推理拖慢 Run 终态，shutdown 等待超时 | 死端口 + 零重试冷却固定 provider 不可达，ws02 链 60s+ → 3.4s 确定性通过 |
| [P2] 宽限期内重启的孤儿不收敛（`9ff395f8`） | 启动收敛只跑一次，被宽限期跳过的行之后再无入口重评 | `converge_orphaned_graph_execution_nodes` 加可选 execution_id 范围并在 `get_graph_execution` 读路径惰性重评同一谓词——新鲜行/租约持有者的保护不变，过期孤儿经正常查询收敛；新回归覆盖"立即重启→PENDING→宽限期结束→查询得 INTERRUPTED" |

### Uranus DAG Studio（`fb40312a`，两张遗留卡合并交付）

借鉴 Dify 工作流编排交互，按已定语义实现——节点=委派任务（对应一个子 Run），边=成功依赖（全部前置 COMPLETED 才启动，分叉分支独立但驱动顺序推进，非并行调度）。

- **画布**：`@xyflow/react` DAG 编辑器——拖拽节点、手柄连线、Delete 删除节点/边、缩放与适应画布。节点卡片只显示 id、profile、目标台与执行状态徽标，任务文本在右侧编辑，不撑满画布。
- **完整保存与回读**：`definition_json` 往返保留节点 id/type/request_text/profile_id/target_planet/x/y 与未知字段；无坐标图按拓扑分层自动布局。"打开"已保存图就地编辑（保存保持 graphId），"另存为"生成新身份；顶栏未保存提示，脏草稿禁运行。
- **节点配置与执行归属**：右侧面板按节点选 Profile（来自 listProfiles）与目标工作台（明示"子任务将显示在该工作台的任务列表中"），贯通既有后端字段；input 节点保留 `{name}` 替换。
- **执行覆盖到画布**：底部条选一次历史执行，节点状态/错误/子 Run 链接按 nodeId 叠加到画布卡片；草稿编辑与历史执行分离。
- **明确上游输入**：连线不携带数据；任务文本中 `{artifacts:<node_id>}` 在委派时替换为上游 Run 的 durable workspace 相对产物路径（零产物→`(none)`；引用未运行节点→该节点 FAILED），首条"写脚本→渲染"链路可验证。
- 首版不含：循环、条件节点、变量表达式、单节点重跑——各自需要新的执行合同。

#### 审核修正（画布闭环复查）

| 问题 | 根因 | 修正 |
|---|---|---|
| [P1] 画布忽略选择事件 | 受控模式下 select 增量只被通知未写回——点节点不更新右侧配置，选中边后 Delete 不生效 | Node/EdgeChange 全部经 `applyNodeDeltas`/`applyEdgeDeltas` 写回；edgeSel 渲染器内追踪，Delete 命中实际选中边 |
| [P1] 迟到的保存回执污染草稿 | 响应无条件置 openGraphId+dirty=false——保存期间继续编辑被误标已保存，打开 B 期间 A 的回执把身份改回 A | `DraftSaveGate`：回执绑定提交时文档身份+编辑版本，不符则仅刷新列表不提交身份 |
| [P2] 执行叠加粘到别的图/改后节点 | 仅按 nodeId 叠加，切图与编辑不解除 | 叠加绑定（选中执行, 画布对象, openGraphId）三元组；编辑/切图即解除，历史详情底部条独立保留 |
| [P2] 历史执行选择重新授权叠加（`本轮`） | selectExecution 把任意历史执行绑定到当前画布，无定义一致性证据；且底部条/轮询未核对 execution.executionId===execSel，选 B 时可显 A | 叠加授权只来自本端发起执行时记录的（execId, 序列化定义）；`overlayStepsFor` 要求选中执行+发起绑定+定义相等三重一致；历史执行仅底部详情。底部条与轮询按 executionId 核对响应身份 |

### 已知未闭环项

- **FE-04 code-server**：FE-04B 宿主适配已实现——`ide_start/status/stop` 托管隔离 standalone 实例（独立 user-data/extensions 目录、15s 就绪超时、重绑重启、退出 kill+reap），CSP 放行 frame，Mars IDE toggle 绑定会话 workspace；**真实 WebView/终端/剪贴板/退出验收仍未执行**，验收通过前不声明 IDE 能力。
- ~~Uranus 图重载/profile~~：已在 `fb40312a` 闭环——DAG 画布保存/回读/节点配置/执行叠加/`{artifacts:<node_id>}` 上游引用全部落地。
- **Neptune**：`glb`/3D 仍是不支持格式（如实显示 unsupported）；Mock client 的 `readArtifactPreview` 恒回 unsupported，预览链路只经真实 sidecar 离线验证。
- ~~WS-02 外部验证~~：已在 `d6584f93` 闭环——`test_subprocess_ws02_workspace_and_delegation_chain` 以真实 `python -m agent.service.local_sidecar` 子进程 + 假 Provider 覆盖 workspace 绑定、read/write 与委派子 Run；`test_sidecar_coldstart.py` 覆盖冷启动授权工具可见性。

### 外部真实场景验收（本轮均未执行，需单独报告）

1. 浏览器 + Tauri 手工：九台切换、并行任务、目录绑定/改绑、冷启动、跨会话 Run/证据跳转、图片视频实际播放。
2. 本地 ffmpeg + provider（优先 Ollama）：真实发起一次 MP4 生成/渲染，核对文件存在、可播放、所属 Run/目录正确。
3. Mars 原生编辑键盘/剪贴板/终端与 code-server 生命周期：FE-04B 已接入（host 命令 + iframe 嵌入 + 会话生命周期清理），待真实环境验收。
