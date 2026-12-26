# 霄的三阶段修复与复验记录

2026-12-26 · 基线 `perf-refactor/2026-12-23` 的 `4e8b565a5`，结果对应本次工作区修订。范围是独立验收发现的问题。第二、三阶段旧表中的完成率已撤回，未重新验收全部 88 项。

## 用户现在可以怎样用

1. 在 Omni 说「以后想做个旅行相册」。霄把原话放进收集箱，先不派工。重开服务后仍能找到。
2. 选择一个事项点「开始」，确认目录、可改范围与核验命令。其他想法继续留在收集箱。
3. 如果程序没通过核验，可从失败的版本返工一次。若选择普通续做，起点仍是自己采用的版本。还没采用过时从确认的基线开始。
4. 如果点了停止，正在等待资料或额度的自动派工不能再入队。本服务内需要一次成功接纳的新手动派工才能解除停止。重复请求和被拒请求都不能解除。重启后不保证保留停止标记。
5. 收到交付说明后，先在项目根目录创建候选副本，再进入新目录查看开发者提供的用法。在候选副本里回到基线，避免改变正在开发的原目录。核验只覆盖已确认的命令，开发者给出的样例可能还需要手动试用。

## 独立验收发现的问题如何处理

| 范围 | 当前行为 | 对应回归 |
| --- | --- | --- |
| A1 收集箱 | 模型只用一个动作字段表达收录、检索与其他操作。收录按原话入库且未开工计分。验收脚本不再通过 RPC 补录失败样本。 | `evals.aelia.omni` 和接线第 1 组 |
| A6、A8 检索与合并 | 限制条数前先匹配原话、目标、下一步、目录、命令、提交和产物。合并掉的旧事项从列表及对话候选中隐藏。打开、停止和续做旧链接时指向主事项。 | `test_stage3_batch1_lifecycle.py` 含 205 条样本 |
| H8 停止 | 在身份和额度查询之后、预约 Run 之前检查停止。取消时使用运行所在会话，失败会返回错误。 | `test_stage2_batch2_coding.py` 在异步加载期间停止 |
| H2 额度 | 评测和正式入口共用 [Codex 账户查询](../../agent/service/codex_quota.py)。只重新核验或查看已有候选无需编程额度。 | 两个事项共用窗口、不可读时暂停以及本机只读查询 |
| H4 云端账本 | 带同一请求键的调用在预留事务中查重。费用结算和回执一起提交。写回执失败保留未结算预留，重试先查账。已结算有回执时复用。 | `test_project_research.py` 注入 SQLite 回执写入失败，用模拟 HTTP 统计实际发送次数 |
| H5 事项费用 | 区分整份报告累计值和本次新增值。重读断点不重复入账。搜索积分取 Tavily 返回的用量，缺失时不推算。Codex 调用次数在实际启动时记录。 | 断点恢复回归、接线第 4 组 |
| D4 版本冲突 | 有足够版本或日期依据时，先移除过时事实，再生成比较与建议。未能裁定的冲突保留说明。 | 固定来源中旧值 30、新值 60 的回归 |
| F3、F6、F7 返工 | 按失败候选关联返工，核对原目标、仓库、许可路径、基线和核验命令。用过的返工入口失效。环境失败不累计成程序缺陷。单独出现超时或文件不存在不再直接判为环境故障。 | `test_codex_work_item.py`、`test_stage3_batch2_evidence_eng.py`、桌面事项卡 |
| E6 交付 | 分列候选副本、开发者使用说明、回到基线的方法与核验输出。 | 真实 Git 仓库打开候选，读取 v2，回到 v1，原仓库 HEAD 不变 |
| J7 私密记忆 | 普通工作台显式指定黑洞范围也不能列举或删除。未指定范围时，删除普通记忆保留黑洞记录及历史。 | `test_stage3_batch4_memory_privacy.py` 与同用户晨报样本 |
| J8 修复经验 | 只在关联的失败候选返工后通过原核验时记录两次提交。仅同用户、同事项、同命令可召回。旧表补充事项字段，无归属的旧记录不参与召回。召回不代表已经应用。 | Git 返工回归、相同命令不同事项的隔离回归 |
| Pluto 与桌面 | 确认母题可以带 `motif` 出处写入记忆。修正晨报模拟数据和事项卡的类型，返工按钮采用后端给出的返工建议。 | Pluto 服务回归、桌面类型检查与组件测试 |

## 本机实测

使用 Ollama 的 `qwen3:8b`。只计入独立验收中可直接对照的五个自然语言任务。修前收录 1/3、摘要 2/2，共 3/5。修后收录 3/3、摘要 2/2，共 **5/5（100%）**。这是小样本复测，不代表长期稳定率。

| 输入要点 | 观察到的结果 |
| --- | --- |
| 以后想做个旅行相册 | 重启 sidecar 后原话仍在，未开工 |
| 京都红叶季三天两夜清单 | 原话入库且未开工 |
| 家庭每月电费清单工具 | 与上一条分别入库，没有要求选择已有事项 |
| 松鼠会议改期 | 摘要含周四、西楼 609，事项无变化 |
| 季度复盘通知 | 摘要含时间、第二会议室、准备内容，未新增事项 |

[Omni 重启测试摘录](../../realtest_reports/aelia-repair-2026-12-26/omni.txt) 中的 A2 通过 RPC 创建两个对照事项，只启动咖啡那条，未进入派工。该项不计入上面的自然语言完成率。

[接线报告](../../realtest_reports/aelia-repair-2026-12-26/wiring-e2e-2026-12-26.md)和[逐项断言](../../realtest_reports/aelia-repair-2026-12-26/wiring-e2e-2026-12-26.json)共 **6/6 组通过**。第 1、2、4 组使用本地模型。研究使用固定 HTTP 文档，另有直接 RPC、真实 Git 和模拟 Codex、合成记忆。这些测试与前述五个样本有重叠，不能相加。

**额度实测**　未指定 `TSAGENT_CODEX_QUOTA_FILE` 时通过 `codex app-server` 只读查询。主力机返回 primary 和 secondary 两个窗口，采样时未达到派工阈值，没有发起真实编程。指定文件时直接读取该样本，更新频率由提供文件的一方负责。

默认按最低剩余窗口减去本库每个在途事项运行的 5 个百分点，再与 50% 比较。比如剩余 52%，另有一个在途运行，按 47% 暂停下一单。这只是估算，不能锁定供应商额度，也看不到其他数据库的并发。读取失败暂停新派工。

## 可复现的检查

在仓库根目录执行。离线命令单独开子 shell，避免关闭随后真实 Ollama 的连接。

```sh
export OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= DEEPSEEK_API_KEY= TSAGENT_LLM_PROVIDER=ollama
(
  export OLLAMA_BASE_URL=http://127.0.0.1:1/v1 TSAGENT_OLLAMA_TIMEOUT=2
  .venv/bin/python -m pytest -q tests --ignore=tests/test_tools_execution.py -m 'not host_integration'
  .venv/bin/python -m pytest -q tests -m host_integration
  .venv/bin/python -m pytest -q tests/test_tools_execution.py -k 'not web_search and not web_fetch'
)
.venv/bin/python evaluation/architecture_verification.py
(cd apps/desktop && npm test)
git diff --check

export OLLAMA_BASE_URL=http://127.0.0.1:11434/v1 OLLAMA_MODEL=qwen3:8b TSAGENT_OLLAMA_TIMEOUT=180
export TSAGENT_QWEN_PORT= TSAGENT_INTENT_MODEL=
.venv/bin/python -m evals.aelia.omni
out=$(mktemp -d)
.venv/bin/python scripts/eval/verify_live_wiring_e2e.py --output-dir "$out"
```

- Python 主回归 1,430 通过、29 跳过，另有 5 项宿主用例单跑。跳过中 17 项依赖真实 DeepSeek，12 项依赖原游戏或调研包。
- 宿主集成 4 通过、1 项缺原游戏材料跳过。离线工具 16 通过，按 CI 约定排除 3 项联网用例。
- 桌面类型检查通过，37 个测试文件共 263 项通过。15 个 Python 文件的 mypy、架构检查和差异空白检查通过。

## 仍需现场验证

- 主力机通过 SSH 隧道调用 Mini 常驻千问的复测结果见[发布前记录](aelia-preflight-2026-12-26.md)。正式后端升级后的现场验证仍待执行。
- 在额度允许时用 Luna Max 实际派工，验证它给出的启动方法能打开真实应用。当前样例只验证了测试仓库的使用说明。
- 真实云端扣费和公网搜索未复跑。故障注入验证的是本地账本的一致性，供应商未知用量仍需要对账。
- [第二阶段](aelia-stage2-summary-2026-12-24.md)和[第三阶段](aelia-stage3-summary-2026-12-24.md)标明已移除的功能仍待单独决定，包括隐藏验收、审美盲评、手机采集和跨机长跑。
