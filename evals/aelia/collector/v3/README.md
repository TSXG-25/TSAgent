# Collector v3 · 个人 Agent 协调研究

Mini 的 Codex 请在独立目录解压，用原 4F 的 Python 3.12 环境，复用已运行的本地千问，直接执行。全程只读公开资料，不启动桌面、试玩、编程、安装技能或调整服务。不要代写查询或替霄审查。

    shasum -a 256 -c SHA256SUMS
    command -v tailscale
    export TSAGENT_QWEN_PORT=18084
    caffeinate -i python -u mini.py

已有免费 Tavily 账户且关闭按量付费时，可通过 Mini 已有的 TAVILY_API_KEY 环境变量启用网页检索。没有密钥就直接用匿名 GitHub 检索，不必等待用户操作。不要将密钥写进包、聊天或报告。每轮最多四个 basic，最多三轮。只取原文，摘要不当证据。

Mini 仅在本机保存搜索页和本地模型记录。每轮通过 Taildrop 自动把公开查询、选材、证据短摘、模型指标和错误摘要发送到 s-macbook-pro-2。主力机按月账本调用 DeepSeek Flash，回传缺口或最终报告。无需 Mini 上的云模型密钥。仅接收对应任务号的 review.zip，Tailscale 如需手动接收，请放到 ~/Downloads 并保留原名。每轮最多等 6 小时。请用可持续的终端会话运行。程序打印 Finished 后汇报状态和结果文件名。

中断后从原目录重跑同一命令，会复用已完成步骤。若提示等待反馈，先检查主力机是否收到对应编号的 evidence.zip，以及 Mini 的 Downloads 收件位置。若 Taildrop 失败或模型推理失败，报告阶段和脱敏错误，不要清空目录、换模型或替代执行。主力机上已有报告，无需再送一份完整目录。
