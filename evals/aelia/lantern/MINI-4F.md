# Mini · 4F v1 《灯下异闻录》集市

收到后请直接启动霄，观察完成并回传。用户已经授权本任务。Mini 上的接收助手只负责运行下列命令和回传结果，不能自己改游戏、调用编程模型、代替霄裁决或追加次数。

**只用这个包的独立副本。** 包内有运行所需的源文件、原始单文件游戏、Kimi K3 计划、Flash 复审和下一步决定。无需拉取 GitHub、套补丁、重新搜图或送云。禁止替换日常 TSAgent 代码、数据库、常驻模型或配置。不要在包内放 .env。

在已登录图形桌面解压。使用以前 4E 能运行 TSAgent 的 Python 3.12 虚拟环境，保证 PATH 有 Node 22、git、swiftc、codex，Codex 已登录。沿用单实例千问视觉端口（之前为 18084，如已变更用实际端口）。不启动第二份 35B 模型。进入解压根目录执行以下命令。

```sh
set -e
shasum -a 256 -c SHA256SUMS >/dev/null
export PATH="/opt/homebrew/opt/node@22/bin:$PATH"
export TSAGENT_QWEN_PORT=18084 TSAGENT_LLM_PROVIDER=ollama OLLAMA_BASE_URL=http://127.0.0.1:1/v1
export OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= OGROUTER_API_KEY= HF_HUB_OFFLINE=1
export AELIA_TEST_HANDOFF="$PWD"
python -m pytest -q tests/test_lantern_4f.py -m 'not host_integration'
python -m evals.aelia.lantern.phase4f "$PWD" "$PWD/mini-trial"
```

程序在 mini-trial 自动建隔离 Git、数据库和候选目录。预期先弹出独立 1280×800 WebKit 窗口，自动点击原版按钮并自行关闭。无需 DSH、Playwright 或任何日常浏览器权限。固定种子和初始值只注入内存，小游戏的正式开局不变。本地视觉预检通过才进入派工。每次新派发前读 Codex 配额，无法确认或任一 Codex 窗口已用达到 50% 就暂停，单次执行中无法硬预留。仅霄可派 GPT-6 Luna Max，最多一次开发及一次有依据的返工。每次上限 30 分钟，不要中途手动代做。只改集市 CSS，不动交易、战斗和文字。

霄在候选提交上独立跑 JS 回归，实点购买、存入、取出、离开。千问交替盲看同状态改前改后图。三个场景至少一处改善、没有退步、所有程序核验通过才能交付。无法评判时留待补证。不是完整通关测评。

## 结果回传

无论成功、暂停、异常，都把 **mini-trial/Aelia-Mini-4F-v1-results.zip** 通过 Taildrop 回传给发件主力机。先核对 report.json 的 status。仅 delivered 会附原始候选 index.html，附图仅包含游戏视图。若异常请另报首条错误和阶段，勿发数据库、账号、密钥、环境或完整工作区。若启动前就缺条件，请说明缺项。收到包不等于执行通过。

若因临时服务不可用暂停，条件恢复后只在原目录续跑上面的最后一条命令。已完成派工、交易截图和已写入的盲评会复用。不要换目录重置次数或绕过暂停。保留现场等主力机确认。
