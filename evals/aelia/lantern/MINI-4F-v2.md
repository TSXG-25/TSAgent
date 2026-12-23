# 霄 · 4F v2 · 自由试玩《灯下异闻录》

Mini 收件后请直接运行本包，让霄决定改什么。用户已授权这个项目。接收助手只负责准备环境、监看、续跑与回传。不要替她玩、指定优化点、写方案、调模型或改游戏。沿用 4F 已交付版，包内没有预写的项目提案。

## 启动

用独立目录解压，在 Mini 已登录、未锁屏的图形桌面，从上次 4C v3.2 捕获成功的终端环境运行。使用 4F 的 Python 3.12 虚拟环境。先打开一个普通 Chrome 空白窗口，确认已授权的 DSH 可用。用 4C v3.2 的 Freefall 0.2.0 原签名构建目录设置 FREEFALL_ROOT，必须为绝对路径。不要重装、重签、改服务、改日常数据库或另起 35B。项目包目录不放 .env。确认无人操作这台机器上的 Chrome，端口 18765 空闲，无其他 AeliaTrial。

```sh
set -e
shasum -a 256 -c SHA256SUMS >/dev/null
export PATH="/opt/homebrew/opt/node@22/bin:$PATH"
export TSAGENT_QWEN_PORT=18084 FREEFALL_PORT=18765
export TSAGENT_LLM_PROVIDER=ollama OLLAMA_BASE_URL=http://127.0.0.1:1/v1
export OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= HF_HUB_OFFLINE=1
test -x "$FREEFALL_ROOT/.venv/bin/python"
test -x "$FREEFALL_ROOT/app/build/freefall-client"
test -x "$FREEFALL_ROOT/AeliaTrial.app/Contents/MacOS/AeliaTrial"
test -x "$HOME/.local/bin/dsh"
command -v node git codex duckduckgo-mcp-server
export LANTERN_V2_PACKET="$PWD"
DEEPSEEK_API_KEY= OGROUTER_API_KEY= python -m pytest -q tests -m 'not host_integration'
caffeinate -i bash scripts/mini_freefall.sh project
```

长任务请用可持续的终端会话，超时至少 7 小时。最后一条命令一次管理所有对局，按需自动接入客户端。不要并行启动另一份。无需手动打开游戏或运行 Codex。只用原有 ChatGPT 登录的 Codex，不用 API 计费。每次新派工前查询额度，任一 Codex 窗口已用达到 50% 或读不到则暂停。快照不能锁定后续单次消耗。

## 云端与预算

本包没有携带任何密钥。优先使用 Mini 已配置的 DEEPSEEK_API_KEY 和 OGROUTER_API_KEY，其次用本机 ~/.tsagent/4f-cloud.json。缺密钥仍先完成原版体验，停在 needs_cloud_keys。此时请通知用户在 Mini 包目录亲自执行以下命令，在两个隐藏输入框填写 DeepSeek 官方密钥及 OGrouter 密钥。保存在当前用户目录的本地文件，权限 0600，明文存储。不要在聊天、脚本、日志或返回包中粘贴密钥。

```sh
python -m evals.aelia.lantern.phase4f_v2 --configure
```

补齐后在原目录重跑启动段最后一条指令。不要删除 mini-v2 或 ~/.tsagent 下的本项目用量账本。主力机已在当月 100 元内为本包划出 18 元，Mini 按 allocation.json 约束本包全部重跑，过月停止。按项目上界费率记账，超时未确认的请求保留预留。禁止绕开预算或独立追加 API 调用。

## 看什么

1. 本地千问和 Freefall 自由玩原版，亲历实战、结局，记录操作中的感想。胜负均可。每局限 90 分钟。操作中断或缺少实战证据暂停。
2. Flash 根据真实观察选择问题、调研词和已有技能。千问用 DSH 在新 Chrome 窗口浏览 Google 图片，结合案例摘要和已有技能提炼方法。只读，不安装、不创建技能，不复制素材。无任何案例时留在调研。视觉结果为空时只能引用确有的文字材料。
3. Kimi K3 制定方案和可核对条件，Flash 复审。仅游戏观察文字和公开调研摘要送云。浏览器截图、游戏图像和技能原文不发给这些评审模型。游戏代码仅交给指定编程执行器。
4. 霄经 AgentService 派 GPT-6 Luna Max，只能改独立仓库的 index.html。独立检查脚本和接口，按候选提交重新实玩。本地视觉转录前后画面，Flash 逐项核对，重大分歧才让 Qwen3.8-Max 文字复核。缺证据时补看录制帧。明确不通过最多返工一次，再从头核验并试玩。两次派工合计上限，不自动合并或发布。
5. 查看 mini-v2/evidence/progress.json 和各局 supervisor.json。停止可在包目录 touch mini-v2/STOP，中断正在运行的编程需用前台 Ctrl+C。恢复后从原目录重跑，复用已完成的对局、已保存的调研、模型结果和派工回执。中途退出的游戏无法恢复内存，只重开未完成的那一局。若已派工但无核验回执，保留现场，不自行再派一单。

## 回传

无论交付、待补证、缺密钥还是中断，均通过 Taildrop 回传 **mini-v2/Aelia-Mini-4F-v2-results.zip** 给发件主力机。核对 report.json 和 report.md，只有 delivered 才附 index.html。结果包含获授权的游戏画面和回执。不要发送浏览器截图、密钥、数据库、完整日志或整个目录。若启动前阻塞，单独说明阶段和错误。请保留原目录供续做。
