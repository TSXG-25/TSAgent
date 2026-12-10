# 事项闭环与代码清理计划

日期 2026-12-08。状态 **已确认，按 a–e 分批实施**。核对基线为 `fd5fc5874`（分支 `integration/workstation-baseline-2026-12-08`，上一轮七步交付已整体提交并通过 CI 同组门禁）。首个开发事项选定为「按 ID 打开列表范围之外的 Task」。

## 交付目标

在 Omni 记下一个想法，确认本次目标与验收方式，交给 Codex 实施。霄独立核验结果并保留 Git 版本。关闭应用再打开，用户仍能从自己采用的那版继续。十个工作台继续提供专业操作，事项、进度与成果在 Omni 汇合。

按六轮推进（2026-12-08 调整：本地编程执行器紧接 Mini；网安逆向排在 Blender 之前）。

1. **本机闭环**。新增事项记录和 Omni 入口，接通一次 Codex 执行、独立核验和版本采用。用已复现的 Task 查询缺陷验收。第一轮再分五批，每批独立验收并提交，有依赖的批次按逆序回退：
   - **a** 文档修订与删除、`SESSION_RUN_ACTIVE` 废弃分支清理（不改行为）；
   - **b** `work_items` 表与 Service 接口，带离线回归；
   - **c** Codex 执行器、worktree 管理与独立核验，用脚本化 JSONL 验证；
   - **d** Omni 事项卡与续做；
   - **e** 派发首单并验收。
2. **Mini 单后端**。迁移正式数据库和运行环境，接通桌面 Omni 客户端和手机快捷指令录入。
3. **本地编程执行器**。在 Mini 上用 Ollama 运行开源编程模型，目标是自用、零 API 费用；模型能力不足由独立核验兜底，不通过不算完成。先复用已有 Codex 接入的本地模型模式，与 Aider 或 mini-swe-agent 做对照：同一本地模型、同一代码基线、同一验收命令，各跑一个小缺陷和一个跨文件改动。两侧 Ollama 上下文长度设为同一足够大的值（避免 Codex 长系统提示被截断造成不公平），记录通过与否、耗时、依据测试失败自行修正的轮数。Codex 本地模式能稳定交付就沿用；接第二个 harness 需有实测收益。
4. **Saturn 简报**。从事项与 Run 的持久状态生成每日简报，显示新增想法、最终失败和待确认事项，保留回原记录的入口。
5. **网安与逆向**。TSAgent 自有 harness 加逆向 Profile（Ghidra headless、rizin/r2pipe、binwalk 等），可选本地去拒答模型。范围限于防守向分析、CTF 与有权分析的软件。首单做防御性静态分析：霄读取静态报告，给出可疑点、对应证据和处置建议，不运行样本。解析器本身也会被恶意文件攻击（如 binwalk 解压路径穿越 CVE-2022-4510），因此解压与解析也在 Mini 上默认断网、可快照还原的 Linux 虚拟机内进行，宿主只读回报告。快照用于还原客体，Mini 的数据库与凭据由宿主边界隔离。样本中的字符串和反编译文本只作为分析材料，工具权限由宿主控制，不因使用本地权重而放宽。
6. **Blender 小样**。沿用同一事项及版本关系，交付独立保存的 `.blend`、预览图和视频。机器检查可打开性及输出参数，用户看样后用一句话提出改动。

## 首个开发事项

**复现已确认**。在临时 SQLite 库的同一会话中创建 501 个 Task。存储层可以按 ID 读取 `task-500`，默认列表返回 500 条且不含它，Service 的 `get_task(task-500)` 抛出 `RuntimeError: coroutine raised StopIteration`。探针只创建和读取 Task，无模型调用。

根因是 `get_task` 查到准确的 Task 后，又用默认上限的 `list_tasks` 查整页，再在结果中查找同一 ID。Pluto 查询已指派任务时也走这个入口。新事项要能按根 Task 续做，这就是一张与新功能直接相关、现有调用方也受益的小工单。 [Service 查询](../../agent/service/service.py) · [存储列表上限](../../agent/runtime_store/sqlite.py) · [Pluto 调用](../../apps/desktop/src/workspaces/pluto/PlutoWorkspace.tsx)

- 按已有的 Task ID 投影该记录的 Run 和子任务。列表仍按现有上限加载，详情查询与列表页大小解耦。
- 用 `tests/test_task_entity.py` 钉住第 501 条按 ID 可打开、有正确 Run 归属、错误会话仍查不到。先运行回归确认基线失败，再在独立 worktree 修复。
- 将这个回归作为第一轮编程事项的验收命令。修改范围以 Task 详情查询及其回归为主。
- **边界**：a–d 批由宿主实现，期间不修改 `get_task` / `list_tasks` 的查询行为。e 批从 d 的已提交版本建独立 worktree，先复现缺陷，再由 Codex 修复，Mars 独立重跑验收。修复只能来自这次派发。
- 这张单只验证管道是否通畅。「执行器报完成但测试失败」由脚本化 JSONL 离线验证；真实试用时再派一张更难、可能诱使执行器改测试的单。

## 事项、会话与版本

| 数据 | 权威记录 |
| --- | --- |
| 原始想法、认可的目标、下一步、已采用版本 | 新建 `work_items`，按租户和用户读写，与根 `task_id` 一对一 |
| 工作目录、素材和对话历史 | 每个事项由系统创建一个独立会话。根 Task 和会话沿用现有归属，跨台委派沿用子 Task 与 Handoff |
| 单次尝试的执行回执、核验、产物与候选版本 | 已有 Run、事件和产物发布机制 |

创建事项时把会话、根 Task 和事项记录一次写入。原话可以先保存，选定项目后再确认目标与范围。绑定仓库时记录当时的基线提交。每一次接纳执行时记录本次起点、工作目录和已确认的核验命令，随后即使事项草稿变化，已接纳 Run 仍用自己的记录。

事项会话保存项目上下文，代码执行使用具体尝试的独立 worktree。实际执行目录登记在当次 Run 上。采用 v2 后又试了失败的 v3，继续时从 v2 的提交建立新 worktree。尚无采用版本时从事项的初始基线开始。每次有改动的尝试保存在本地事项分支，Run 记录起点与候选提交号。采用更新事项的版本指针，合并和发布由用户决定。

Omni 提供「记下」「开始」和「继续」。选中事项即可取到根 Task、后台会话和所采用的版本。主页展示该事项的尝试及已采用版本，进行中、待核验、失败等信息从 Run 状态和证据投影。一个已通过核验的候选仍可等待用户采用。

### 接入现有入口

- `SunWorkspace` 承载事项列表和详情。普通对话与各工作台的任务入口沿用各自的会话。
- `LocalAgentServiceClient` 增加事项读写和派发所需的方法。现有 `create_task`、`get_task`、`list_runs_for_task` 与 `delegate_run` 提供根 Task、执行历史和委派树。事项详情从持久关联读取全部相关执行。
- 创建和派发从 AgentService 进入。Omni 在调用时传事项 ID，Service 查出持久身份与当前采用版本。Mars 显示原有 diff 与命令证据，Omni 在同一事项回看。
- 同一会话已能并行接纳多个 Run。事项会话的职责是隔离上下文和默认目录。代码同时执行时的文件隔离由各尝试的 worktree 保障。 [并行回归](../../tests/test_v23c_service_e2e.py)

## Codex 执行与独立核验

c 批只实现 Codex 一个具体执行器，不提前抽象。重点是把三类事实分开记录：执行器回执、Mars 独立核验、用户采用的 Git 版本。起点与改动范围由 worktree 决定，进程运行位置（宿主机或虚拟机）是另一维度，两者可组合；后者在第 5 轮需要时再接。

已经核对本机 `codex-cli 0.146.0` 的 `--json`、`--cd`、`--sandbox` 和全局审批选项。派发前确认可改范围、验收命令和工作目录。Mars 在获准的 worktree 启动非交互进程，任务通过标准输入传递，标准输出接收 JSONL。在受控的运行配置中把工作区写权限限定在本次尝试，并为核验使用本次的临时路径。 [Codex 非交互模式](https://learn.chatgpt.com/docs/non-interactive-mode)

```sh
codex --ask-for-approval never exec --json --sandbox workspace-write \
  --cd "$attempt_dir" -
```

| 可见事实 | 来源 |
| --- | --- |
| 已派发、运行中 | 现有 Run 头及实际进程启动 |
| 执行器退出 | Codex 的 `thread.started`、`turn.completed` 或 `turn.failed` 以及实际进程退出状态。相关 `item.*` 记入执行记录 |
| 核验通过或失败 | Mars 在 Codex 退出后独立读取 diff、执行事先确认的命令并记录结果 |
| 已采用 | 用户选择，通过事项记录写入对应候选版本 |

只有独立核验通过的 Run 可以进入完成状态。核验展示新增、删除和修改过的文件。测试文件、验收脚本或相关配置如果被改动，结果里单独标明，按已确认的验收目标判断能否采用。核验命令和目录沿用派发时的记录。

用霄开发 TSAgent 时，宿主从固定版本运行。Codex 修改尝试 worktree，核验在该副本和临时数据库中运行。该次 Git 提交由宿主记入事项分支，使用固定的 Git 身份，提交信息带事项 ID 和 Run ID；Codex 不直接写主仓库的 `.git`。运行中的后端版本由单独的部署动作更新。

### Worktree 依赖与清理

- Python：仓库无可编辑安装，worktree 内用主 `.venv` 运行 pytest，导入的是 worktree 自身代码。
- 前端事项：各 worktree 按 `package-lock.json` 执行 `npm ci`，共享 npm 缓存（单份 `node_modules` 约 191 MB）。
- 产物与版本记录落盘后删除临时 worktree，保留仍可回看或采用的候选提交引用。

### 数据库与离线命令

- Sidecar 已支持 `--database <临时路径>` 和 `TSAGENT_RUNTIME_DB`。默认路径为 `~/.tsagent/runtime.db`。核验拉起 sidecar 时显式指定数据库和工作区。桌面 LC16 已采用 `--database` 指向临时库，可沿用同一接法。 [Sidecar 参数](../../agent/service/local_sidecar/lifecycle.py) · [LC16 启动](../../apps/desktop/tests/localAgentServiceClient.test.ts)
- Python `TSAgent` 门面有独立的 `database_path` 参数。直接构造门面的验收场景也传临时路径。 [Python 门面](../../agent/api.py)
- 首单的定向核验使用仓库离线环境。全量核验沿用 CI 的门禁分组。

```sh
OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= \
  TSAGENT_LLM_PROVIDER=ollama OLLAMA_BASE_URL=http://127.0.0.1:1/v1 \
  python -m pytest -q tests/test_task_entity.py
```

开发侧验收用脚本化的 Codex JSONL 与真实临时 worktree，验证执行回执、退出和独立核验的串联。使用实际 Codex、Mini 和手机的试用单独记录结果。

## 这次要做的减法

文档清理与功能实现各自成批。先把现行操作和唯一的验收证据移到后续文档并改入口引用，再删除被取代的稿件。

| 动作 | 对象 | 依据与处理 |
| --- | --- | --- |
| 修订 | `docs/features.md`、`docs/contracts/service-wire.md` 和 `service.py` 的委派注释 | 三处仍把会话写成单 Run。按现有并行合同修正，说明子会话的作用是隔离历史和工作上下文。Wire 文档里已撤销的 `setSession` 调用口径也改成显式会话参数 |
| 核对归属 | `docs/ui/motion-prototype.html` | 工作树中已删除但未纳入基线提交；`docs/ui/transitions-and-style.md` 仍链接它。确认是否保留后，恢复文件或同步改掉引用 |
| 删除旧稿 | `docs/ui/mercury-frontend-plan-2026-11-23.md` | 已明确由多窗口浏览器方案取代，旧资料卡设计没有当前用途。链接指向实施方案和能力说明 |
| 合并后删除 | `docs/quality/workstation-repair-plan-2026-11-14.md` | 已被独立工作台计划取代。将 WS 修复批次中仍独有的交付与未验记录合并到现行档案，再更新 `frontend-delivery-2026.md` 和独立工作台计划中的引用 |
| 校准状态 | Mercury 多窗口实施方案、Mars 开发助手闭环计划 | 文首仍写「待实施」。让阅读入口指向后续的能力说明或实施交接，沿用各自已记录的验收结论 |

清理代码从已确认的三个点开始。

- **Task 详情绕道查整页**。留给 e 批由派发的首单修复，a–d 不处理。
- **会话排他残留**。`SESSION_RUN_ACTIVE` 在运行代码中只剩错误定义和 Service 转译。清掉这条失去来源的错误分支，沿用同一 Run 的活跃与租约判断。将 `_assert_session_run_available_tx` 改成说明实际职责的孤儿 Run 收敛入口，沿用已有三处调用和事务行为。 [当前孤儿收敛](../../agent/runtime_store/sqlite.py)
- **客户端连接路径**。迁移远程模式时复用已有 HTTP transport 和 DTO。把远程地址和凭据接进现有客户端工厂。一个客户端实例选择一条实际连接路径。

后续清理从 Service、Store 和 Desktop 三条调用链查到实际消费者。确认已取代的入口、过期分支或重复查询后才提交对应删除，并跑覆盖该入口的回归。变更范围以调用关系和行为证据为准，目录新旧与减少行数只作参考。

## 后续部署与验收

Mini 承载正式 sidecar 与唯一数据库。服务保持回环监听，Tailscale 私网入口先接认证，认证后限定读写范围，再进入 Service。手机快捷指令的凭据只允许录入想法，桌面凭据承担查询、派发和审批。远程模式的 Tauri 连接 Mini，Mini 上的路径和媒体展示按各自协议逐步接通。首轮远程验收只走手机录入、桌面打开事项、看进度与回读产物。 [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve)

### 首轮过线条件

1. 在 Omni 记下原始问题并确认范围。两个事项能分别打开自己的工作历史。
2. 从旧代码的独立 worktree 派发首单。回执可见，原缺陷复现消失，Mars 重跑定向验证并显示实际 diff 和测试结果。
3. Codex 声称完成而独立测试失败的用例保持失败。被修改的测试或验收相关文件在详情中可见。
4. 采用一个通过核验的提交，重开应用后仍读到同一原话、历史、提交和结果。再试一版失败后，从采用提交续开下一次修改。
5. 旧计划的引用迁走，现行并行说明对齐回归。删除误导性分支以后，同会话并行、同一 Run 重复执行拦截与孤儿 Run 收敛仍按现有合同工作。

真实试用时，在 Mini 登录已配置的 Codex，选定一个已提交的 TSAgent 基线，主力机关闭应用后重连，查看进行中或已完成的同一事项及结果。完成这次试用后再记录其验收结论。
