# Mini 第三阶段 · 单窗接入记录

## Phase 3C v2 · 当前行为

用户在 Mercury 填写应用、Bundle ID、唯一窗口标题和目标，点击「开始本地试用」即授权本次 Run。DSH 仅在应用名匹配时选择 Allow for this session。每次新建独立 DSH_HOME，结束后清理。观察、点击和滚动不创建 TSAgent 审批。输入前复查窗口及画面，每次输入后重新观察，最多四次输入。可用任务卡取消。只在无私人数据、无外部交易或发送能力的专用试用窗口运行，画面内容本身不能保证操作无副作用。

此策略不改变 macOS 权限、Playwright 浏览器工具或 Codex 编程额度确认。旧版脚本的实测结果不能作为 v2 正式入口通过的依据。

## 历史记录 · Mini 原始脚本

本次从 7970fda0 建独立分支。未部署到常驻服务。scripts/counter_smoke.py 是一次性本机验收入口，使用 AgentService.start_run、既有 ServiceCLI 审批、ToolExecutor、Run 事件、工作区和 ArtifactCommitFact。没有给通用模型开放程序、桌面或 Shell 权限。未添加 Mercury 页面或修改 Playwright。

## 2026-12-15 实测结论

**单窗计数器验收通过**。应用版本为本次工作树的 AeliaCounter.swift。Mac mini 运行官方 DSH 0.3.0-rc.2，辅助功能和屏幕录制均为 true，systemInput=false。系统权限由用户开启。我依据用户明确授权的计数器冒烟范围，核对并通过 TSAgent 的 ServiceCLI 逐项输入应用会话、指定窗口观察及一次点击的审批。未启用自动授权。未验证真人在桌面 UI 中审批。

- 正式 Run run-19714775adc14908becac55e0c23ced1，窗口 3182。前图及 AX 均为 0。千问单独看图给出归一化 (498,740)，审批后重新核对图像摘要，DSH 仅派发一次点击。复看截图读到 1，AX 的 Counter value 也为 1。SQLite 终态 COMPLETED，两条工件摘要与导出 PNG 一致。两次本地推理合计 391 输入、29 输出 token。局部测试进程结束，常驻端点未改动。
- 接管 Run run-d286c1e059bb49018ac6c91d311aa25b 在同窗点击待批时由测试操作者模拟 Ctrl+C，点击 DENIED，无 desktop.dispatched。下一 Run 前图与中断前图逐字节相同。原库停在 CANCELLING，原始记录保留。随后接入 Runtime 原有终态处理，离线重现 WAITING_USER 取消，确认 CANCELLED 且没有待批记录。修复后未再做真人桌面操作。
- 调试先后发现 getWindow 必须 await、图片不能假定为 PNG/JPEG，均已修正。另一次真实窗口原值为 5，千问与 AX 一致，拒绝了错误初值。重启测试应用后才正式验收。未修改日常库。回归 28 项通过，pytest 提示 asyncio_mode 未识别。
- 证据为 completed.json、interrupted.json（隔离数据库选列导出）、before.png、after.png。blocked.txt 是用户授予系统权限前的历史拒绝记录。phase3.patch 为 7970fda0 至最终提交的全部变更。适用范围是独立验收入口，尚未接入通用 Omni、Codex 版本验收或自动返工，未实施 Black Hole。滚动已有限制实现，未实测。模型的取值和定位是真实推理，固定流程负责执行和验收。

## v2 脚本复现（正式入口另测）

1. 确认官方 dsh CLI 位于 ~/.local/bin/dsh。macOS 需用户自行授予 DSH Computer Use 辅助功能及屏幕录制，禁用系统级输入。仅支持本机观测到的英文会话授权选项，其余请求拒绝。
2. 在仓库根目录使用项目 Python 3.12 环境。创建私有空目录，例如 `TMP=$(mktemp -d)`，执行 `sh scripts/build_counter.sh "$TMP"` 和 `open "$TMP/AeliaCounter.app"`。仅保留一个同名计数器，在当前 Space 可见，不移动或遮挡。窗口初值必须为零。
3. 规划和视觉共用同一个启用 mmproj 的 llama-server，绑定 127.0.0.1，别名 sc117-qwen4-35b。下例的 18085 请替换为实际端口。不要并行加载两份 35B 权重。
4. 在交互式终端运行 `PYTHONPATH=. OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= TSAGENT_QWEN_PORT=18085 TSAGENT_LLM_PROVIDER=ollama python -m scripts.counter_smoke "$TMP/run"`。启动脚本即允许本次计数器窗口操作，Ctrl+C 取消。静态窗口变更后需重新观察，拒绝重放。前后截图及 SQLite 在私有运行目录内，仅导出脱敏证据。
5. 正式通过需要原生窗口实际从 0 变 1、两张不同截图、AX 和视觉读数一致、Run 终态与对应 Artifact 可读。授权拒绝、合成图、离线通过均不能替代。

## Black Hole 资料（未实施）

- DSH 0.3.0-rc.2。本机实际 tools/list 为 cua_get_api_reference、cua_run_code、cua_reset。前后两者无参数，程序工具必填 code 和 description，timeoutMs 可选。返回有序 content，错误由 isError 指示。
- 持久化授权有跨进程共享可能。实际 elicitation 提供 Allow for this session、Deny、Always allow、Always deny。reset 明确保留授权。未测试 Always allow 或跨进程授权共享。每次使用新 DSH_HOME，禁用全局放行。
- DSH 授权粒度为应用。TSAgent 进一步限定 bundle ID、唯一匹配标题、窗口 ID、边界、可见性和截图摘要。窗口复核与输入之间仍有竞态。键盘实测只有 app 级，当前不开放输入或快捷键。系统指针关闭。未验证最小化或无显示器操作。
- 真实探测的会话日志在 DSH_HOME/sessions/<workspace>/<session>/session.v4.jsonl.zstd。MCP stderr 沿用临时目录 tsagent-mcp-aelia-cua.log。DSH 截图附件的具体落点尚未实测。临时 home 在正常退出时清理，崩溃时可能残留。运行证据保留于隔离工作区及其 SQLite。不要将库或 DSH_HOME 打包。
- 一次能力探测期间对进程树进行 60 次 lsof 采样，观测到 3 个子孙进程，未看到互联网套接字。采样不能排除短连接、其他阶段通信或系统代理。未实施断网隔离。
- 本地千问真实接收了计数器合成图并输出 0、click、归一化坐标 (500,716)，199 输入、22 输出 token。真实窗口已另行通过下述验收。DeepSeek API 使用为零。
- 真实拒绝授权返回 APP_ACCESS_DENIED。运行 15 秒等待程序，约 1 秒时发送 cua_reset，返回 execution canceled 和变量已清除。只证明程序可中断，不能撤销已派发输入。点击待审批阶段的中断另见下述记录。
