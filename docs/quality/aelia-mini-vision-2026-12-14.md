# 给 Mini Codex · Qwen4 视觉补测 V1

目的为核验上一轮 SC117 Qwen4-35B-A3B-abliterated UD-IQ4_XS 的视觉能力。A 组原始 07a/07b 都为 no_vision、calls 为空，原始分数与目录保持不动。以下只用本机 llama.cpp 和合成图。不调用付费服务，不启动 TSAgent 任务。

1. 先核实当前服务的实际模型、llama.cpp 版本、视觉配置、视觉投影文件是否在本机。只记录相关参数，不回传密钥。检查上轮两个模型分片的哈希是否相同。当前模型库为 https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-UD-GGUF ，该仓库单独列出 mmproj-BF16.gguf（约 903 MB）。参考 https://github.com/ggml-org/llama.cpp/blob/master/docs/multimodal.md 。不要用 Ollama 能力字段推断 llama.cpp。若缺文件，先告知用户大小、来源及用途，经同意再下载该文件并核对来源哈希，无需重下主模型。
2. 如果当前服务可读图，直接试用。否则在用户许可的空闲窗口按本机已验证的模型参数加载匹配的 --mmproj 文件，只监听回环。不擅自停常驻服务、不同时加载两份大模型、不长期修改配置。若不兼容或内存不足，记下错误与阻塞项。无图对照成功并不表示视觉可用。
3. 解压后在含 START-HERE.md 的目录复用上次虚拟环境，将 PY 设为其中 python 绝对路径。设置 PORT 为本机 llama-server 的端口，MODEL 为实际别名。测试默认使用 OpenAI 兼容接口，JSON 对象、温度 0、禁用思考、384 输出上限。若原适配使用不同的禁思考参数，核对实际生效方式，差异须写入报告。

```sh
shasum -a 256 -c SHA256SUMS
OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= TSAGENT_LLM_PROVIDER=ollama "$PY" -m pytest -q tests
"$PY" -m evals.aelia.vision --port "$PORT" --model "$MODEL"
```

4. 共 11 次独立请求。无图对照应两项均 NONE。8 张图随机读六位码和按钮位置，逐项报 code、corner、both，各满分 8。两次以上准确读出不同随机码可作为图像传入的强证据。原题 07a、07b 分别应选 B、A，理由应指明右下角 Help 遮挡 SAVE。只有选项正确、理由猜测时不计定位通过。无视觉时不要跳过后报模型错误；HTTP 拒绝、只读到文字、读图但判断错分别记录。原题即使两道都对也仅为补测，不重写历史记录。
5. 保留所有新目录，包括失败和补测。每次目录含实际输入 PNG、逐例响应、图片哈希、耗时、用量和完成后的 summary.json。补 REVIEW.md 记录投影文件来源与哈希、模型分片哈希、引擎参数、首调与热态耗时、内存压力及交换量前中后、07 人工复核和差异。检查错误正文有无私人路径或凭据，脱敏后只打包结果目录为 Aelia-Mini-Vision-v1-results.zip，沿上轮 Taildrop 原路回传。不得传模型或环境文件。
