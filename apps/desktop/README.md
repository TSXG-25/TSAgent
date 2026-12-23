# TSAgent Studio

TSAgent Studio 通过 `AgentServiceClient` 连接本地 Python 后端、Mac mini 常驻后端，或使用内存演示数据。
首次安装请先按[项目首页](../../README.md)准备 Python 依赖和 Chromium。

## 本机桌面

在仓库根目录执行下列命令。首次启动时复制的配置指定本地模式。已有配置会保留。

```bash
source .venv/bin/activate
cd apps/desktop
npm ci
cp -n .env.example .env
TSAGENT_LLM_PROVIDER=ollama npm run tauri:dev
```

开发宿主用 stdio 管理一个 Python 后端，重载界面复用同一进程。修改 Python 源码或启动配置后需要重启宿主。使用桌面端时无需另外启动 HTTP 服务。

## Mac mini 常驻后端

连接 Tailscale，双击仓库根目录的 [TSAgent-Mini.command](../../TSAgent-Mini.command)。也可以在 `apps/desktop` 执行 `npm run tauri:mini`。本机需要 Node.js 22.12+、Rust 和桌面端 npm 依赖。按 SSH 提示在终端输入 Mini 的登录密码，保持终端开启。单独检查健康状态和当前模型可运行 `npm run tauri:mini -- --check`。

窗口标题区和侧栏显示 **Mac mini · SSH**。前端使用独立的 `127.0.0.1:4174`，本地模式继续使用 4173。Tauri 通过 Node 桥接器和私有 Unix 套接字连接 `tsxg@100.93.111.60`，SSH 将请求转发到 Mini 的 `127.0.0.1:8765/rpc`。启动器固定了 Mini 的 Ed25519 主机公钥，沿用 `tenant-local` 和 `user-local`。模型由 Mini 的服务配置决定。

Mini 模式不启动本机 Python，不切换到本地后端。会话、任务和工作区路径属于 Mini，本机文件不会自动同步。退出该窗口后启动器关闭隧道，Mini 后端继续运行。隧道断开后退出并重新启动 Mini 模式。

## Local development

```bash
npm ci
VITE_AGENT_SERVICE_MODE=mock npm run dev
```

默认使用 Mock client。切换到本地 sidecar 时必须显式配置：

```bash
VITE_AGENT_SERVICE_MODE=local \
VITE_TSAGENT_TENANT_ID=tenant-local \
VITE_TSAGENT_USER_ID=user-local \
VITE_TSAGENT_SESSION_ID=session-desktop-local \
npm run dev
```

`VITE_TSAGENT_SESSION_ID` 可选；未提供时在一次 App composition-root 生命周期内生成一次，
不会在每次创建 Run 时变化。在 Tauri 应用里，local 模式由 host 注入
`window.__TSAGENT_SIDECAR_BRIDGE__`；纯浏览器开发时没有该 bridge，
client 自动走 loopback HTTP transport（`VITE_TSAGENT_SIDECAR_URL`，默认
`http://127.0.0.1:8765`），需要先用 `python -m agent.service.local_sidecar --http`
启动 sidecar。健康检查失败或配置缺失只显示 Backend unavailable，绝不会自动回退到 Mock。

构建静态产物：

```bash
npm run build
```

## 当前覆盖

- Omni（Sun）会话工作台：tenant 级会话侧栏（搜索 / 工作台过滤 / 工作区归档与拖拽）、
  整会话 Run 线程、审批卡片、Artifact 列表与 `readArtifact` 预览；
- Omni 事项收集、确认范围、派发、独立核验与采用版本；
- 星球工作台：Mercury（浏览与调研）、Venus（文稿）、Earth（人格）、Mars（IDE / code-server）、
  Jupiter（记忆与星图）、Saturn（调度）、Uranus（图编辑）、Neptune（媒体）、Pluto（母题）；
- 全局 Composer：跨工作台的 `@planet` 委派、草稿按 tenant/session/target 持久化、
  附件记录与会话归属；
- Run 列表与 Run Inspector；Conversation / Workflow / Stage / Task 状态；
- Checkpoint 与 `RESUME_EXACT` 请求交互；
- Artifact metadata、opaque reference、内容预览与 Verifier 状态；
- 使用 exclusive `afterSequence` 的 append-only 事件时间线；
- `event_id` 去重、`sequence_number` 排序与断开后续读模拟；
- `cancelRun()` 的显式取消请求、稳定 request ID 与幂等错误投影；
- `ACTIVE → CANCELLING → CANCELLED` 的权威 Snapshot/Event 状态展示；
- `TIMED_OUT` 状态展示，以及取消/超时后已验证部分产物和未执行任务的保留摘要；
- 取消按钮只在 `ACTIVE` 显示，断开、卸载或事件重连不会隐式调用取消；
- `RUN_NOT_FOUND`、幂等冲突、非法 Resume、cursor 过期等 Service Error 展示；
- 从请求输入创建一个新的 Run；运行时由 composition root 显式决定；
- 中英文 i18n（`app/i18n.ts`），随系统语言选择。

## 前端边界

页面只依赖 `src/types/service.ts` 中的 `AgentServiceClient`，组合根由
`src/service/clientFactory.ts` 显式选择 `MockAgentServiceClient` 或
`LocalAgentServiceClient`。Desktop-3 提供 Local client 与 Tauri transport；Desktop-4a
负责 health bootstrap、稳定 identity 和失败可见性。

Desktop-4b1 将 Run 生命周期集中到 `src/features/runs/runController.ts`：
`startRun()` 返回 durable handle 后立即 hydrate Snapshot，使用 exclusive
`afterSequence` polling 增量读取事件，按 `event_id` 去重，并在终态停止 polling。
Snapshot 是页面事实，事件只负责唤醒增量刷新；完成后的用户可见文本直接来自 durable
`RunOutput`，不会由前端重新调用 LLM 生成。

Desktop-4b2 继续通过同一 Controller 委派 Resume/Cancel，并刷新真实 Artifact metadata。
UI 不选择 Resume action、不生成取消策略、不访问 artifact path；五类终态
`COMPLETED / BLOCKED / FAILED / CANCELLED / TIMED_OUT` 分别消费 Service 的公开投影。

## Desktop-4c MVP-2 real local-chain harness

`npm run test:desktop4c` 使用测试专用注入 bridge 启动真实 Python JSONL
sidecar，并通过 `LocalAgentServiceClient` 验证 health、Run、事件 cursor、Artifact
投影、进程重建、取消和 watchdog 边界。它不会让桌面进程直接读取 SQLite 或 workspace。
真实 Provider 不可用时，DT02/DT06/DT08 记录为 `PROVIDER_ERROR`/`DEFERRED`，不会被
标成 capability PASS；仓库没有 Tauri/Rust host 时，手动 Tauri smoke 也保持
`DEFERRED`。证据归档到 `realtest_reports/desktop/desktop_mvp2_e2e.json` 和 `.md`。

真实本地 Provider 验收可显式固定为已安装的 Ollama 模型，并关闭回退：

```bash
DESKTOP4C_FORCE_OLLAMA=1 \
OLLAMA_MODEL=qwen2.5:14b \
npm run test:desktop4c
```

该开关只存在于测试 harness；它不改变 Python Runtime 的 Provider 选择逻辑。
DT05 需要一个可恢复 Run fixture；在没有 deterministic launcher 注入点时保持
`DEFERRED`，不把失败的能力前置条件误报为桌面 Runtime 失败。

`src/service/localTransport.ts` 定义 JSONL protocol seam，
`src/service/tauriSidecarTransport.ts` 定义 request correlation、超时、进程退出和关闭
语义，`src/service/localAgentServiceClient.ts` 负责 public DTO 到 wire DTO 的映射。
Tauri/Rust host 通过 `TauriSidecarBridge` 注入实际 child-process 实现；本轮不引入
FastAPI、WebSocket，也不在页面中隐式 fallback 到 Mock。

### Desktop-1 Local JSONL Contract

Desktop-1 已冻结 `docs/adr/0025-desktop-local-transport-contract.md` 定义的
stdin/stdout JSON Lines envelope。Desktop-2 已实现 Python sidecar，Desktop-3 已实现
真实 Local client contract；在 `VITE_AGENT_SERVICE_MODE=local` 时页面通过该入口运行。

协议方法表与 wire 类型的唯一来源是 `agent/service/wire_schema.py`；
`scripts/gen_wire_types.py` 生成 `src/service/wire.generated.ts`
（方法清单、`WireParams`/`WireResult` 映射），`tests/test_wire_schema.py`
对生成的产物做漂移检查。协议已包含 `list_runs`、`list_sessions`、
`list_artifacts`、`read_artifact`、`read_events`、`subscribe_events` 等 60+
方法，历史 Run 与会话浏览走这些查询合同，前端不读取 SQLite。

Desktop-2 sidecar 的本地启动入口为：

```bash
python -m agent.service.local_sidecar \
  --database /path/to/runtime.sqlite \
  --workspace-root /path/to/workspace
```

sidecar 的 stdout 只输出 JSONL 响应，诊断信息输出 stderr。

`RunSnapshot`、`ArtifactSummary` 和 `RunEvent` 是稳定的公开 DTO。Artifact 内容经
`read_artifact` 合同在 Mock 与 Local 两侧都可用；客户端不提交任意本地路径，也不读取
SQLite、checkpoint payload 或 Runtime 内部对象。

## 边界

原始展示剧本仍在 `src/mocks/runData.ts`，但页面不直接导入它；Mock Adapter 负责把剧本转换为 ADR-0021 DTO，再由 view mapper 投影成界面模型。

Tauri Rust 壳在 `src-tauri/`（sidecar spawn、托管 code-server 的 IDE 生命周期、
目录选择器）。仍不包含 REST、Pause、拖拽 Workflow 编辑器或真实 Provider Desktop E2E。
D4c 只冻结桌面客户端与 AgentService 的取消 DTO/状态契约；真实 Provider 取消证据属于已冻结的 D4b。

## D4c contract checklist

The UI boundary is intentionally fact-driven:

| Case | Expected contract |
| --- | --- |
| UI01 | `ACTIVE` enables one `cancelRun()` request. |
| UI02 | `CANCELLING` disables the button and is not rendered as `CANCELLED`. |
| UI03 | `run_cancelled`/Snapshot moves the view to `CANCELLED`. |
| UI04 | `TIMED_OUT` is shown as its own terminal state. |
| UI05 | Verified partial artifacts remain visible after interruption. |
| UI06 | Event-stream disconnect or component unmount does not call `cancelRun()`. |
| UI07 | Repeated cancellation uses the same Run-scoped request ID. |
| UI08 | Terminal Runs do not expose a cancel action. |

`npm run build` is the current automated contract gate. `npm test` runs the
Vitest suite — service/controller unit tests plus jsdom DOM tests under
`tests/dom/` — and `npm run typecheck` verifies that every future
`AgentServiceClient` adapter implements `cancelRun()` and that the public DTOs
remain free of Runtime/SQLite imports. The desktop job in CI runs typecheck,
tests, build, and the Rust `cargo test` suite under `src-tauri/`.
