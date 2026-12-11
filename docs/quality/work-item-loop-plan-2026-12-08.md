# 霄的事项工作方案

第一轮已完成 a–d 批。Omni 可记录想法、确认范围、派发给 Mars、查看各次尝试并采用已核验的提交。下一批从这个基线派发第 501 条 Task 详情缺陷，验证真实 Codex 首单。

## 你会怎么用

你在 Omni 跟霄说「任务多了以后，有些任务明明存在，点开详情却报错。先帮我记下来。」霄保存你的原话。等你想做时，点开这件事，确认要改哪个项目、允许改哪里、怎么证明修好了。

1. **交给 Mars 做。** Mars 从你选定的 Git 版本开一个临时代码副本，交给 Codex 修改。本次改动写进这个副本。
2. **回 Omni 看结果。** Codex 交回执行记录后，Mars 读取实际改动，自己再跑你确认的测试。你能看到改了哪些文件、测试结果，以及测试文件是否也被改过。
3. **挑一版采用。** 每次有改动的尝试都有可取回的 Git 版本。你采用第二版后，如果第三版做坏了，回到事项点「继续」就从第二版出发。合并和发布由你另行决定。

**事项**就是你要办的那件事，记住原话、确认过的目标、采用的版本和下一步。系统给每件事一个**会话**，保存项目和讨论记录。每点一次开始或重试，就有一次**尝试**（代码里叫 Run），记录那次执行、核验和交付物。在 Omni 看全局，需要专业操作时进入对应工作台。

## 六轮怎么交付

| 顺序 | 做成后你能做什么 | 怎么判断做到了 |
| --- | --- | --- |
| **1. 本机事项闭环** | 在 Omni 记想法，把代码任务交给 Mars，看到结果后挑一版继续。 | 修好上面的任务详情问题。你采用一个通过核验的版本，重开应用后还能查到它并从它续做。 |
| **2. Mini 单后端** | 主力机连到 Mini 上的霄。手机用快捷指令随手记一个想法。 | 手机记下的事项在桌面出现。关掉桌面再连，仍能打开同一事项、查看进度和产物。手机授权只允许录入想法。 |
| **3. 本地免费编程** | 在 Mini 上用 Ollama 跑本地模型做代码任务，模型推理零 API 费用。 | 先试 Codex 的本地模式，再和 Aider 或 mini-swe-agent 对照。用同一模型做一个小缺陷和一次跨文件改动，看实际改动、测试和返工表现。选出的路线沿用同一套版本记录和独立核验。 |
| **4. Saturn 每日简报** | 每天看新记了哪些想法、哪些执行最终失败、哪些事等你决定。 | 简报上的条目和已保存的事项、尝试一致，点开能回到原记录。 |
| **5. 防守型逆向分析** | 把一份静态分析报告交给霄，让它整理可疑点、出处和处置建议。 | 每个判断能回到报告证据。文件解析在断网且可还原的虚拟机里完成，TSAgent 接收报告。 |
| **6. Blender 和视频小样** | 提一个造型想法，例如行星徽章，拿到 Blender 工程、预览图和转台视频。 | 机器检查文件能打开、模型和输出参数符合要求。你看样后说「外环加宽一点」，新版本从你采用的小样继续。 |

## 第一轮验收看这四件事

1. **两件事各有自己的记录。** 在 Omni 分别记下两个想法，各自打开时都能看到对应的项目和尝试历史。
2. **首单真的把缺陷修掉。** 派发前能复现任务详情打不开。Codex 在独立副本修复，Mars 重跑约定的测试，页面能看见改动和测试结果。
3. **完成状态有证据。** 用脚本模拟 Codex 报告完成、测试返回失败的情况，页面按核验结果显示失败。改动涉及测试、验收脚本或相关配置时，详情明确标出。
4. **隔天还能接着做。** 采用第二版后重开应用，原话、历史、Git 版本和核验结果依然能查到。第三版失败后，再次继续的起点仍是第二版。

## 实施附录

### 两个实现参考

- **Nimbalyst 的成果审阅。** 事项记录关联每次尝试的成果，点代码进 Mars，点文稿进 Venus，点媒体进 Neptune。 [桌面演示](https://github.com/nimbalyst/nimbalyst#what-you-get)
- **Hermes 的提交核验。** 核验结果绑定实际检查的 Git 提交，用户采用时引用这条通过的核验记录。 [验收约定](https://hermesagent.com/docs/user-guide/features/kanban#pr-completion-contracts)

### 第一轮分五批

每批独立验收和提交，存在依赖时按逆序回退。开发基线是 `fd5fc5874`，分支为 `integration/workstation-baseline-2026-12-08`。

| 批次 | 交付 |
| --- | --- |
| a · 已提交 | 合并过时文档的有效记录，更新引用，删除已废弃的会话互斥错误分支。 |
| b · 已实施 | 支持记下和读取事项、修改目标和下一步、采用已通过的版本。离线回归验证创建回滚、用户归属和重启后的采用记录。 [Service 接口](../contracts/service-wire.md#work-items-omni) |
| c · 已实施 | 确认项目和范围时保存基线，通过 `codex exec --json` 执行，在干净的候选提交副本独立核验。离线测试用真实 Git worktree 和脚本化的 Codex 回执覆盖通过、失败、取消和重启后续做。 [执行回归](../../tests/test_codex_work_item.py) |
| d · 已实施 | Omni 首页分为事项和对话。事项详情保存原话、项目、目标和下一步，每次尝试关联自己的 diff、核验与成果入口。待处理区支持确认范围和逐次标记已看，采用版本另行选择。 [界面回归](../../apps/desktop/tests/dom/omniWorkItems.test.tsx) |
| e · 部分通过 | 首单（2026-12-11）：`7b983fe7` 先提交失败回归（1 失败 7 通过），真实 Codex 产出候选 `8ffe53693`（只改 `service.py`、`sqlite.py`），Mars 在干净副本重跑 8 项通过、退出码 0；集成分支已快进到该提交。运行在 `/private/tmp` 的验收库，Omni 中的采用与续做尚未在正式数据库验证。**待验最后一项**：第二单修 `list_tasks` 的 `child_task_ids` 只统计当前页的问题（父任务在页内、直属子任务在页外时列表漏掉）。① 先提交失败回归；② 在日常 Omni 记下 → 开始 → 确认范围 → 派发 → 核验通过后点「采用」，记下 `candidate_commit`；③ 重开应用，从同一事项派发一次小修改，第二次回执的 `base_commit` 等于刚采用的 `candidate_commit` 才算通过。 |

d 批离线联调用 Chromium 操作 Omni，通过 HTTP Sidecar、临时 SQLite 库和 Git 仓库完成三次尝试。采用 v2 后刷新，v3 核验失败且界面无法采用，v4 的起点仍是 v2 的提交。点击 v4 的 Mars 入口可进入执行工作台。Codex 在本轮由输出 JSONL 的脚本代替，真实派发归 e 批。

### 首个开发事项

临时 SQLite 库里创建 501 个 Task 后，存储按 ID 能读到 `task-500`。Service 的 `get_task` 取到该行后又查了一页默认上限 500 条的列表，再在这页里找同一个 ID，抛出 `RuntimeError: coroutine raised StopIteration`。Pluto 查询已指派任务也通过这个入口。 [Service 查询](../../agent/service/service.py) · [存储列表上限](../../agent/runtime_store/sqlite.py) · [Pluto 调用](../../apps/desktop/src/workspaces/pluto/PlutoWorkspace.tsx)

修复目标是详情按已查到的 Task 投影关联 Run 和子任务，列表继续按原上限查询。`tests/test_task_entity.py` 的回归验证第 501 条可按 ID 打开、Run 归属正确、其他会话无法读取。先在基线复现失败，再让 Mars 在候选版本独立跑同一项核验。`get_task` 和 `list_tasks` 的查询行为由 e 批首单负责，a–d 批保留复现起点。

### 事项与版本怎么存

- `work_items` 按租户和用户读写，与根 `task_id` 一对一。创建事项时会话、根 Task 和事项记录一次写入。随手记下只进入事项列表。点「开始」才进入待确认范围，确认后点「交给 Mars 执行」才创建 Run。已开始的事项更改目标后需要重新确认。跨台委派沿用子 Task 和 Handoff。
- c 批的 `confirm_work_item` 在同一事务绑定事项会话的工作区并保存初始基线。再次确认同一仓库可以改范围和核验命令，基线仍指向第一次确认的提交。派发快照记录工作目录和命令，已有采用版本时从对应核验记录的提交开始。
- 事项会话保存上下文和默认目录，同时接纳的 Run 各用自己的 worktree。宿主用固定 Git 身份在事项分支保存候选提交，提交信息带事项 ID 和 Run ID。Mars 核验固定下来的候选提交，将 Run、提交号和核验结果写入同一条记录。事项采用时直接引用该提交的通过记录，Omni 从这条记录回看改动和测试，下一次执行从其中的提交开始。 [并行回归](../../tests/test_v23c_service_e2e.py)
- `SunWorkspace` 承载 Omni 事项入口。`LocalAgentServiceClient` 调用 Service 的事项读写和派发接口。`create_task`、`get_task`、`list_runs_for_task` 和 `delegate_run` 提供现有任务树和执行历史。Service 据事项 ID 读取持久身份与采用版本，Omni 和 Mars 回看同一批执行证据。

b 批以根 `task_id` 标识事项。`adopted_verification_run_id` 引用该事项内的一条核验记录，记录保存候选提交、命令和退出码。离线回归通过 Sidecar 的 JSON 分发入口采用 v2，再注入 v3 失败记录并重开数据库，按原引用读回 v2 的提交与通过结论。 [事项回归](../../tests/test_work_items.py)

### Codex 怎么执行，Mars 怎么核验

c 批实现一个 Codex 执行器。Worktree 确定代码起点和改动目录，进程运行的位置由执行环境决定。第 3 轮据实际对照选择模型和 harness，第 5 轮按防守分析需要接入虚拟机。

派发前确认可改范围、工作目录和验收命令。c 批由 Mars 在本次 worktree 启动 `codex exec`，通过标准输入传任务，通过 JSONL 收执行记录。已核对本机 `codex-cli 0.146.0` 支持所用参数。将来遇到需要接续 Codex 对话上下文的场景时，再评估 `app-server`。 [Codex 非交互模式](https://learn.chatgpt.com/docs/non-interactive-mode)

```sh
codex --ask-for-approval never exec --json --ignore-user-config --sandbox workspace-write \
  --cd "$attempt_dir" -
```

| 页面展示 | 依据 |
| --- | --- |
| 已派发、执行中 | Run 记录和进程启动，保留 `thread.started` 与相关 `item.*` 事件。 |
| 执行器已退出 | 实际退出状态及 `turn.completed` 或 `turn.failed` 事件。 |
| 核验通过或失败 | Mars 读取实际 diff，独立执行已确认的命令。新增、删除、修改的文件和验收相关改动都可见。独立核验通过后 Run 才进入完成状态。 |
| 已采用 | 用户所选候选 Git 提交对应的通过核验记录。 |

Codex 的工具写入范围是编辑 worktree 和这次尝试的临时目录，工具的网络访问关闭。由宿主按已确认路径检查实际改动，再以固定 Git 身份保存候选。Mars 另开干净的 worktree，从这个提交跑核验。核验记录、测试输出和 Run 终态在 SQLite 同一事务发布。候选保存在 `item/<task_id>/<run_id>`，临时目录在结束时清理。核验在 Seatbelt 下运行：尝试目录可以位于 `~/.tsagent`，核验可读其中的项目文件，默认的 `.env` 读取限制继续生效。网络只允许本机回环连接。核验继承 `HOME`、`USER`、`LOGNAME`、`LANG`、`LC_ALL`、`LC_CTYPE` 和 `TMPDIR`，`PATH` 在宿主搜索路径前加上项目 Python 所在目录，并显式设置离线变量。Codex 和核验各有超时（30 分钟 / 15 分钟），超时记为 `CODEX_TIMEOUT` / `VERIFICATION_TIMEOUT` 并结束进程组。sidecar 崩溃时的残留 worktree 尚未自动回收，后续在启动时清理孤儿尝试目录并执行 `git worktree prune`。 [Codex 沙箱配置](https://learn.chatgpt.com/docs/config-file/config-reference) · [Git worktree](https://git-scm.com/docs/git-worktree)

开发 TSAgent 自身时，宿主运行固定版本，部署通过单独动作更新运行版本。Python 测试用宿主的虚拟环境，从候选副本导入源码。前端依赖按确认的范围准备，可按锁文件安装并共享 npm 缓存。

Codex 工具和 Mars 核验分别拿到当前副本的工作区、临时数据库和离线模型配置。Codex 登录凭据由 CLI 自己读取。macOS 核验使用现有 Seatbelt 配置，离线 CI 使用明确允许的本地执行。首单使用仓库离线测试配置，全量沿用 CI 分组。 [Sidecar 参数](../../agent/service/local_sidecar/lifecycle.py) · [Python 门面](../../agent/api.py)

```sh
OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= \
  TSAGENT_LLM_PROVIDER=ollama OLLAMA_BASE_URL=http://127.0.0.1:1/v1 \
  python -m pytest -q tests/test_task_entity.py
```

离线回归覆盖初始基线后主分支继续变化、用户本地未提交内容、采用 v2 后 v3 核验失败、重启后从 v2 派发 v4。另有越出确认路径、CLI 缺终态回执、取消和旧数据库升级用例。实际 Codex 派发、Mini 重连和手机录入各自在对应轮次记录试用结果。 [执行回归](../../tests/test_codex_work_item.py)

### 后续轮次的实现约束

- **Mini。** 正式 sidecar 和数据库统一搬到 Mini。服务保持回环监听，通过 Tailscale 私网入口认证后转入服务。桌面凭据允许查询、派发和审批，手机凭据只允许录入。Tauri 远程连接复用 HTTP transport 和现有 DTO，首轮走手机录入、桌面打开事项、看进度和回读产物。 [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve)
- **本地编程。** 固定请求、模型、足够的 Ollama 上下文、代码基线和验收命令，分别试 Codex 本地模式与一个备选 harness。记录实际通过情况、耗时和根据测试错误修正的轮数。Codex 本地模式达到日常使用要求就沿用，需要第二个 harness 时以对照结果定。 [Codex 接入 Ollama](https://docs.ollama.com/integrations/codex)
- **防守分析。** 首版由 TSAgent 读取静态报告，可用本地模型归纳证据。断网的 Linux 虚拟机承接文件解析和解压，快照用于还原客体，数据库与凭据留在宿主侧。样本字符串、反编译文本和报告作为分析材料，调用权限由宿主控制。离线验收用受控样例验证报告能回传、证据能定位。
- **媒体小样。** 每版交付独立保存的 `.blend`、预览图和视频，记录采用的版本。机器检查工程可打开、模型非空及帧数和时长，视觉效果由你看样决定。

### 文档和代码减法

a 批已经修正会话并行的说法和过时的 `setSession` 文档，移除 `SESSION_RUN_ACTIVE` 残留并沿用现有活跃 Run 与租约规则。旧工作台计划的交付记录已并入前端档案，早期 Mercury 方案和动效原型已删除并更新引用。 [前端交付档案](frontend-delivery-2026.md) · [动效与样式](../ui/transitions-and-style.md)

后续随着 Service、Store 和 Desktop 的调用迁移，确认入口、分支或重复查询已被取代后再删除，跑覆盖对应入口的离线回归。首单处理 Task 详情绕道查询，Mini 迁移处理客户端连接路径。
