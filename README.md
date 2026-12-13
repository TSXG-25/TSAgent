# TSAgent

面向复杂工程任务的长期运行 Agent Runtime。项目当前重点是：在模型能力不稳定、进程
重启、取消和多客户端接入时，仍然保持可验证的执行事实。

## 在 Mac 上启动桌面工作台

从 GitHub 默认分支拉取源码。准备好 Git、Xcode 命令行工具、Python 3.12、Node.js 22.12 或更高版本、Rust 和 Cargo。下列步骤使用 Apple Silicon Mac、本地 Ollama 和项目内的 Python 虚拟环境。

```bash
git clone https://github.com/TSXG-25/TSAgent.git
cd TSAgent
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-desktop.txt
python -m playwright install chromium
cd apps/desktop
npm ci
cp -n .env.example .env
TSAGENT_LLM_PROVIDER=ollama npm run tauri:dev
```

首次运行前请启动 Ollama 并准备 `qwen3:8b`，也可用 `OLLAMA_MODEL` 指定已安装的模型。桌面端读取 `apps/desktop/.env`，缺少模式配置时默认进入演示。已有用户请沿用自己的租户和用户 ID。不要把密钥写入 `VITE_*` 变量。

日常数据默认保存在本机 `~/.tsagent/runtime.db`。拉取代码不会传输个人数据库、项目文件或登录状态。切换到新机器时请单独规划数据迁移。同一机器更新前先退出旧客户端，备份数据库及工作目录。

Mars 内嵌 IDE 需要 `code-server`，派发代码事项需要已登录的 `codex`，Neptune 视频渲染需要 `ffmpeg`。详见[功能清单](docs/features.md)、[桌面配置](apps/desktop/README.md)和[本机验证范围](docs/quality/deployment-audit-2026-12-13.md)。

## 当前状态

```text
Runtime Platform
  Context Isolation         ✅
  Durable SQLite Store      ✅
  AgentService + Events     ✅
  Crash/Resume              ✅
  Workspace / Effect Truth  ✅
  Cancellation / Timeout    ✅
  Orphaned Run Convergence  ✅（worker lease 过期自动收敛为 RUN_WORKER_LOST）

Agent Loop（执行架构）
  Native Tool Calling        ✅（DeepSeek OpenAI 兼容 / Ollama /api/chat）
  Parallel Tool Scheduling   ✅（concurrency_safe 池化 + 排他屏障，保序提交）
  Streaming Output           ✅（assistant_delta 事件流经 EventBus → run_events → CLI）
  SKILL.md Progressive Load  ✅（load_skill 按需加载技能说明）
  Workflow as Tool           ✅（run_workflow，专用工作流保持可恢复）
  Provider Retry/Fallback    ✅（连接类错误重试 3 次后降级，60s 探测恢复）

Memory（两层）
  Durable Facts              ✅（SQLite + 证据门禁：sensitive/secret/forget 策略层）
  Long-term Knowledge        ✅（ReMe sidecar：reme_search 工具 + 每轮 auto_memory
                                后台蒸馏，服务懒启动自动拉起）
```

能力合同和回归门禁已建立；真实 Provider 的能力结果始终单独记录，
不会用离线 golden self-check 冒充模型验收。

## 架构概览

```text
CLI / Desktop / future REST
              ↓
         AgentService
              ↓
 ApplicationContext / SessionContext / RunContext
              ↓
          Runtime spine
              ↓
       SqliteRuntimeStore
```

执行主链是：

```text
INIT → CONTRACT（意图分析与授权）→ LOOP（模型原生 tool calls）
     → FINISH（goal/effect 机械校验后才允许声明完成）
```

Loop 内每个 tool call 经 `EffectAuthorization` 按调用校验后走统一的
Executor/Verifier/Effect-Truth 路径；同一轮里连续的只读/检索类调用并发执行
（`concurrency_safe` 池化，上限 4），写与执行类调用做屏障串行，结果按模型顺序提交。

普通动作失败不会偷偷启动第二套 Planner 循环；结构性失败经过统一的
`FailurePolicy → RecoveryDirective`。所有成功声明都必须有对应的执行或 Artifact evidence。

记忆分两层：

- **Durable Facts**（`agent/memory/`）：SQLite 持久事实，写入走
  `InteractionEvidence → MemoryLearningProvider → policy → commit evidence`
  管线，`scope="user"` 落到 `{tenant}:{user}` 命名空间跨会话共享；
- **Long-term Knowledge**（ReMe sidecar）：Markdown workspace +
  BM25/wikilink 检索，`reme_search` 为 loop 只读工具，每个完成轮次
  fire-and-forget 交给 `auto_memory` 蒸馏；服务懒启动，不可用时优雅降级。

完整当前架构见 [docs/architecture.md](docs/architecture.md)，历史决策见
[docs/adr/](docs/adr/)。

## 目录职责

```text
agent/              Runtime、Context、Service、Orchestrator、Loop、Skills、
                    Compiler、Executor、MCP 客户端
agent/loop/         单 agent 原生 tool-calling 循环（toolset/runner/prompt/workflow_tool）
agent/memory/       事实学习管线与生命周期（learning/persistence/long_term/各分层）
agent/mcp/          MCP 客户端（DuckDuckGo 检索、ReMe 长期记忆 sidecar）
agent/runtime_store/  Durable SQLite Store（run heads/events/leases/工件事实）
skills/             SKILL.md 技能说明文件（load_skill 渐进加载）
apps/desktop/       Desktop UI 与本地传输适配器
benchmarks/         子系统合同与离线集成 Dataset / Oracle
evals/              能力评测 Dataset、Oracle 和报告工具
evaluation/         历史全局门禁、Metrics、FailBoard 与趋势检查
realtest_reports/   经脱敏的真实 Provider 证据归档
tests/              单元、合同和离线集成回归
tools/              受 Workspace/RunContext 约束的工具实现
```

`input/` 和 `output/` 是本地 Runtime workspace，不是源码或测试 fixture，默认不会被 Git
跟踪。测试所需文件应放在对应 Dataset 或 `tests/fixtures/` 中。

## 命令行与离线测试

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-desktop.txt
.venv/bin/python -m playwright install chromium
OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= \
  TSAGENT_LLM_PROVIDER=ollama OLLAMA_BASE_URL=http://127.0.0.1:1/v1 \
  .venv/bin/python -m pytest -q tests --ignore=tests/test_tools_execution.py -m "not host_integration"
```

该命令运行离线回归；被排除的工具执行/真实 Provider 测试可能访问公网、使用本机执行环境
或调用真实 API，不属于默认离线验证。

启动交互式 AgentService CLI：

```bash
source .venv/bin/activate
TSAGENT_LLM_PROVIDER=ollama python main.py
```

此模式要求本机 Ollama 已启动，且配置模型（默认 `qwen3:8b`）可用；如使用默认
`auto` 模式，可配置 `OPENAI_API_KEY` 使用 DeepSeek。CLI 每轮结束后会继续显示输入提示；
`/cancel` 可请求取消当前 Run，`/resume <run_id> [JSON 证据对象]` 可续接等待用户的 Run，
`exit` 退出。

联网检索通过本地 DuckDuckGo MCP stdio server 提供，不需要搜索 API key；上面的依赖安装会
安装 server，启动前需激活该虚拟环境以让其命令位于 `PATH`，首次检索时由 TSAgent 自动启动。
检索仍需要网络连接。搜索免 API key 不等于整个 Agent 不需要模型：可使用本地 Ollama，或
单独配置远程 LLM Provider。

只运行 v2.4A Planner Dataset 的确定性自检：

```bash
.venv/bin/python -m evals.planner.report --self-check
```

当前 Dataset 位于 `evals/planner/dataset.json`，共 50 个 case。真实 API 或本地模型测试
需要自行配置 Provider 凭据，结果必须与离线回归分开归档。

## 工程循环

新增能力遵循：

```text
ADR → Dataset → Oracle → implementation → offline regression → real-provider evidence
```

每项能力都要明确区分：

- Capability Outcome：模型/Provider 是否完成用户目标；
- Runtime Correctness：状态、权限、Artifact、事件和副作用是否符合合同；
- Provider Error：外部服务不可达、超时或协议错误。

## Provider 策略

`auto` 模式默认 DeepSeek 优先、Ollama 兜底：

- 连接类错误（timeout/network/传输层）重试最多 3 次（`TSAGENT_LLM_PROVIDER_RETRIES`），
  4xx/认证类错误不重试直接降级；
- 降级后每 `TSAGENT_LLM_PROVIDER_RETRY_AFTER`（默认 60s）探测一次 DeepSeek，成功即切回；
- 单请求超时 `TSAGENT_LLM_TIMEOUT`（默认 120s），Ollama `TSAGENT_OLLAMA_TIMEOUT`（默认 120s）；
- Run 预算 `TSAGENT_MAX_RUNTIME_SECONDS`（默认 300s）/
  `TSAGENT_MAX_STATE_TRANSITIONS`（默认 48 次 loop 迭代）。

## 版本边界

Runtime 状态机、取消策略、分布式执行的进一步变化必须通过新的 ADR 和 Dataset 进入工程循环。

## License

Copyright 2026 TSXG-25.

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE).
