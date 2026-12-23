# Mini · Qwen4 资料收集 v2

给 Mini 上的 Codex。独立解压，用上次 4F 的 Python 3.12 环境运行一次，给足 45 分钟。复用本地常驻千问，不改服务、代理、游戏、数据库或密钥，不运行试玩、桌面代理、云模型。不要替千问拟词、选站、补证或重做。请在项目包目录运行。

    shasum -a 256 -c SHA256SUMS
    command -v duckduckgo-mcp-server
    export TSAGENT_QWEN_PORT=18084 TSAGENT_LLM_PROVIDER=ollama
    export OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= DDG_ALLOW_PRIVATE_URLS=0
    python -u collect.py

将 Aelia-Mini-Qwen-Collector-v2-results.zip 传回主力机。先确认只含公开材料、决策与测量信息。若启动失败或中断，保留 collection.json 并告知最后阶段和脱敏错误。不要回传密钥、原始推理或终端日志。每组完成后重建结果包，组内最新进度看 collection.json。

- fixed 独立固定阅读。四段虚构中英文规则，不检索。检查版本、模式、时点、上限、算术和证据归属。
- online 仅给原任务，最多六步决策、四轮检索、五页正文。千问自己决定下一步。开放搜索用 DuckDuckGo MCP 或 Bing RSS，后续可选择 wiki，一轮并查两个预设游戏百科。报告须区分开放发现和专题库辅助，不将预设站点当成自主选题。搜索摘要、错误字符串不作为报告材料。
- diagnostic 最后独立重放 v1 关键词，记录 MCP 返回片段、解析计数和 Bing 标题。另发一次 DuckDuckGo HTTP 请求检查验证页和结果标记。独立请求不能证明前一次 MCP 请求或历史 v1 的具体原因。诊断结果不提供给模型。
- review_required 仅表示简报已生成。matched 只核对短引文是否存在于指定正文，需复核语义、来源相关性和算例。模型开启思考，记录用时及 token。未查到的资料保留缺口。
