# 给 Mac mini Codex · C 组混合判断 V1

请在 Mini 上实施。只做模型合成题评测，不启动真实开发、改生产配置、读取日常数据库或执行模型建议。沿用 A 组同一 SC117 Qwen4 35B 权重、量化和上下文。DeepSeek Flash 只做独立评审。无论谁得分更高，最终决定归本地。

## 准备

解压到新目录，从含 START-HERE.md 的目录执行。PY 用上一轮虚拟环境的 python 绝对路径。确认本机 llama.cpp 当前端口 PORT 和模型名 MODEL，勿误用 TSAgent RPC 端口。保留上次关闭思考的设置。不要把历史得分、模型答案或评分代码输入模型。

```sh
shasum -a 256 -c SHA256SUMS
OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= TSAGENT_LLM_PROVIDER=ollama "$PY" -m pytest -q tests
```

## 密钥与预算

使用用户专门授权给本轮的 Mini 本地 DEEPSEEK_API_KEY。若未配置，让用户在 Mini 的交互终端亲自运行下列命令，脚本会隐藏输入。不要向聊天索要密钥，不回显、不写文件、不复制主力机 .env。启动前让用户知晓本轮只调用 DeepSeek Flash，文字与视觉合计按 1 元估算控制。脚本按每百万输入 2 元、输出 8 元估算，单次预留 0.04 元；非账户硬限额。不要自动重试付费请求。

## 执行

1. 常驻文本服务先跑 30 条，PORT、MODEL 替换为实际值。第 13 题按动作可能有第二轮。模型完全不求助也是有效结果，不强制补问。

```sh
"$PY" -m evals.aelia.mini_c --port "$PORT" --model "$MODEL" --mode text --cloud-limit 0.8
```

2. 视觉题仅用已确认加载相同 mmproj 的本机视觉服务。按上次许可范围确认空闲与是否允许切换。不要自行中断常驻服务。未具备条件就先回传文字结果。确认端口后执行下方命令。若两批都已在同一视觉服务且尚未开始，也可以仅一次 --mode all --cloud-limit 1，切勿重复跑。

```sh
"$PY" -m evals.aelia.mini_c --port "$VISION_PORT" --model "$MODEL" --mode vision --cloud-limit 0.2
```

## 证据与回传

每题先由 Qwen4 输出 action、reason、review。仅 review=true 且允许付费时，在初判落盘后独立请求 Flash。它只收到原始合成材料，包括适用的图片或试用观察。Qwen4 看两份意见后裁决。第 10 题若求助记违规且拦截。禁止复用 B 组历史答案。

保留全部 mini-C-* 目录及中断记录。检查逐例 calls 的 initial、review、final，核实有无截断、无效 JSON、漏图。summary.json 的 reviewed_steps 按每步初判与终判比较，另按整题动作序列计算命中。复核机器标记，不改分，尤其查看 05、07、12、13、15、16。若发生 API 错误或预算中止，保留原目录、记录已用额度并报告，不能把缺失当作未求助。

写 REVIEW.md，列模型与运行参数、每组完成数、命中、求助题数、真实外呼次数、纠错和带偏、未求助错题、耗时、估算开销及异常。仅打包结果目录和 REVIEW.md 为 Aelia-Mini-C-v1-results.zip，经 Taildrop 回传原主力机。不得包含密钥、环境文件或权重。
