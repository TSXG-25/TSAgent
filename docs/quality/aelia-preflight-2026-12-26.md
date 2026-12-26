# 霄 · 2026-12-26 发布前复核

## 结果和边界

- Mini 千问同会话连续六题最终 **6/6（100%）**，仅代表本组样本。见[历轮逐题原文和原始回答](../../realtest_reports/aelia-fidelity-2026-12-26/samples.md)及[末轮 JSONL](../../realtest_reports/aelia-fidelity-2026-12-26/fidelity-5.jsonl)。首轮 5/6，通知增加承诺和提醒。恢复历史后中间轮严格计 2/6，暴露原文丢失、跨轮串用和相对时间收窄。改用原始输入后 5/6，第 3 条连接失败。重建临时转发后 5/6，改写多出通知后再决定安排的含义。补充保持动作关系的要求后整组重跑，没有拼接通过样本。
- [Omni](../../realtest_reports/aelia-fidelity-2026-12-26/omni-2.txt) 3/3。两项自然语言请求及一项 RPC 控制用例，含重启后查收集箱和仅启动指定事项。
- [接线](../../realtest_reports/aelia-fidelity-2026-12-26/wiring-e2e-2026-12-26.md) 6/6 组，[逐项证据](../../realtest_reports/aelia-fidelity-2026-12-26/wiring-e2e-2026-12-26.json)。两次 5/6 的失败也已留存。研究补查生成查询后复述了输入里的历史尝试，1024 与 2048 token 均截断。明确查询对象只含合同字段后在原 1024 上限通过。使用固定本地 HTTP 文档，研究结果为 needs_user，已验证来源、去重和成本写入，未验证公网搜索或真实 Codex。诊断途中另有一次连接中断，未计为成功。
- 真实任务组有重叠，不相加。全部使用本地推理，未调用 DeepSeek 或真实 Codex。记录的真实评测标准输出和错误日志中 `REME_UNAVAILABLE` 命中 0 次。未验证正式设备切换后的常驻日志。
- 离线主回归 1436 项通过、29 跳过。宿主 4 项通过、1 项缺素材跳过。工具 16 项通过、3 项联网用例按约定排除。桌面类型检查、263 项测试、架构检查、26 文件 mypy 与 Git 空白检查通过。最后一次提示词措辞调整后另跑了 20 项定向回归和整组摘要，未再重复全部接线。主力机临时端口及新库实测健康响应为 `ok/ready`。发布命令仅做语法检查，未推送、合并或部署。

## 复验方法

主力机在 `perf-refactor/2026-12-23` 的 `9599e4e4` 上修改。只用既有 SSH 隧道，未修改 Mini 的模型或常驻服务。每组临时建库，隔离 HOME，使用同一常驻模型 `sc117-qwen4-35b`。不使用日常 runtime.db。离线命令见[原记录](aelia-repair-2026-12-26.md)，真实模型部分改用以下命令。运行前请确认本地端口已转发到 Mini 的 18084。

```bash
set -e
out=$(mktemp -d)
mkdir "$out/home"
export HOME="$out/home" NO_PROXY=127.0.0.1,localhost
export OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= DEEPSEEK_API_KEY= OGROUTER_API_KEY= TAVILY_API_KEY=
export TSAGENT_ENABLE_REME= TSAGENT_REME_URL= TSAGENT_INTENT_MODEL=
export TSAGENT_LLM_PROVIDER=llama_cpp TSAGENT_QWEN_PORT=18084 TSAGENT_QWEN_HOST=127.0.0.1
export TSAGENT_OLLAMA_TIMEOUT=300 OLLAMA_BASE_URL=http://127.0.0.1:1/v1
.venv/bin/python -m evals.aelia.fidelity >"$out/fidelity.jsonl" 2>"$out/fidelity.err"
.venv/bin/python -m evals.aelia.omni >"$out/omni.txt" 2>"$out/omni.err"
.venv/bin/python scripts/eval/verify_live_wiring_e2e.py --output-dir "$out" >"$out/wiring.out" 2>"$out/wiring.err"
grep -c REME_UNAVAILABLE "$out"/*.err "$out"/*.out || true
.venv/bin/python -m mypy agent/service/codex_quota.py agent/project_decision.py agent/project_research.py agent/service/codex_work_item.py agent/service/service.py agent/service/wire_schema.py agent/service/local_protocol.py agent/flash_budget.py agent/memory/long_term.py agent/memory/persistence.py agent/work_item_chat.py agent/cognition/intent_engine.py agent/orchestrator/planner.py agent/project_cloud.py agent/runtime_store/sqlite.py agent/runtime.py agent/mcp/reme.py agent/mcp/servers.py agent/loop/runner.py agent/loop/toolset.py agent/orchestrator/context_builder.py evals/aelia/omni.py evals/aelia/fidelity.py scripts/eval/verify_live_wiring_e2e.py agent/conversation/state.py agent/conversation/__init__.py
```

只有在本轮收到原文时，才依据该原文改写。意图解析生成的执行说明可能省略原句，独立直答保留原始用户输入。显式续接仍允许指代解析。直答按意图选择长期记忆、事实、交接摘要和仓库摘录。保留已持久化的对话轮次，避免破坏重启续聊。没有输出修剪、任务关键词分支或二次模型裁判。

ReMe 默认关闭。设置 `TSAGENT_ENABLE_REME=1` 或非空 `TSAGENT_REME_URL` 表示普通会话允许发送本轮问答。已标记 `memory_scope=blackhole` 的会话即使开启也不会注册搜索或派发自动记忆。隔离依据是 SessionContext 的实际范围，不从名称猜测。启用路径用模拟侧车验证，未在 Mini 安装或开启 ReMe。

## 待确认后执行的发布命令

以下命令尚未执行。当前本机 main 为 `968ac2850`，可快进。Mini 是单实例，采用先预置新版本、再短暂停机切换的方式，不能保证零中断。先暂停客户端写入和定时任务，确认没有在途任务。旧版本提供共用 Python 环境，切换后保留整个旧目录。只切换 backend，不操作 sc117。工作区与日常数据库位置不变。

保存下面一段为 Bash 脚本，在仓库根目录运行。若远端已分叉、依赖变动或 Mini 已切过版本，停下来重新核对。备份保留在 Mini 本机。

```bash
set -euo pipefail
test -z "$(git status --porcelain)"
git fetch origin main
git switch main
git merge --ff-only origin/main
git merge --ff-only perf-refactor/2026-12-23
git diff --exit-code 968ac2850 HEAD -- requirements.txt requirements-lock.txt requirements-desktop.txt
rev=$(git rev-parse HEAD)
git push origin main
ssh aelia-mini "mkdir -m 700 \"\$HOME/Library/Application Support/TSAgentMini/$rev\""
git archive HEAD agent tools scripts skills workflows main.py tasks.json AGENTS.md \
  requirements.txt requirements-lock.txt requirements-desktop.txt input output |
  ssh aelia-mini "tar -xf - -C \"\$HOME/Library/Application Support/TSAgentMini/$rev\""
ssh aelia-mini bash -s -- "$rev" <<'MINI'
set -euo pipefail
umask 077
base="$HOME/Library/Application Support/TSAgentMini"
old="$base/968ac2850"
new="$base/$1"
bak="$base/pre-$1"
db="$HOME/.tsagent/runtime.db"
label=local.tsxg.tsagent.backend
domain="gui/$(id -u)"
plist="$HOME/Library/LaunchAgents/$label.plist"
test "$(plutil -extract WorkingDirectory raw -o - "$plist")" = "$old"
test -x "$old/.venv/bin/python"
test -d "$old/data"
test -f "$db"
cd "$new"
ln -s "$old/.venv" .venv
.venv/bin/python -m agent.service.local_sidecar --help >/dev/null
mkdir "$bak"
cp -p "$plist" "$bak/original.plist"
.venv/bin/python - "$plist" "$bak/next.plist" "$new" "$db" "$base/workspace" <<'PY'
import plistlib, sys
src, dst, root, db, workspace = sys.argv[1:]
with open(src, "rb") as f:
    p = plistlib.load(f)
p["WorkingDirectory"] = root
p["Umask"] = 0o077
p["ProgramArguments"] = [root + "/.venv/bin/python", "-u", "-m",
    "agent.service.local_sidecar", "--http", "8765", "--database", db,
    "--workspace-root", workspace]
env = p["EnvironmentVariables"]
env.update(TSAGENT_LLM_PROVIDER="llama_cpp", TSAGENT_QWEN_HOST="127.0.0.1",
           TSAGENT_QWEN_PORT="18084", TSAGENT_ENABLE_REME="0", TSAGENT_REME_URL="")
with open(dst, "wb") as f:
    plistlib.dump(p, f)
PY
plutil -lint "$bak/next.plist"
curl -fsS http://127.0.0.1:18084/v1/models | grep -q sc117-qwen4-35b
test "$(sqlite3 -readonly "$db" "SELECT count(*) FROM run_heads WHERE run_status IN ('CREATED','RUNNING','CANCELLING','WAITING_USER','SUSPENDED','BLOCKED')")" = 0
launchctl bootout "$domain/$label"
while /usr/sbin/lsof "$db" >/dev/null 2>&1; do sleep 1; done
sqlite3 "$db" ".backup '$bak/runtime.db'"
ditto "$old/data" "$new/data"
cp "$bak/next.plist" "$plist"
launchctl bootstrap "$domain" "$plist"
curl -fsS --retry 10 --retry-delay 1 --retry-connrefused \
  -H 'Content-Type: application/json' \
  --data '{"id":"check","method":"health","params":{}}' http://127.0.0.1:8765/rpc |
  .venv/bin/python -c 'import json,sys; r=json.load(sys.stdin); print(r); sys.exit(not (r["ok"] and r["result"]["status"]=="ok" and r["result"]["service"]=="ready"))'
MINI
```

切换后从桌面确认旧事项、记忆可读，模型为 `sc117-qwen4-35b`，确认无异常后恢复写入。若已停旧服务但尚未覆盖 plist，直接用原 plist 执行 bootstrap。若已切换且尚无新写入，主力机在同一发布提交上执行以下回退。恢复写入后不得直接覆盖数据库，应先对账。

```bash
ssh aelia-mini bash -s -- "$(git rev-parse main)" <<'MINI'
set -eu
base="$HOME/Library/Application Support/TSAgentMini"
bak="$base/pre-$1"
db="$HOME/.tsagent/runtime.db"
label=local.tsxg.tsagent.backend
domain="gui/$(id -u)"
plist="$HOME/Library/LaunchAgents/$label.plist"
test -s "$bak/runtime.db"
if launchctl print "$domain/$label" >/dev/null 2>&1; then
  launchctl bootout "$domain/$label"
fi
while /usr/sbin/lsof "$db" >/dev/null 2>&1; do sleep 1; done
sqlite3 "$db" ".backup '$bak/after-switch.db'"
sqlite3 "$db" ".restore '$bak/runtime.db'"
cp -p "$bak/original.plist" "$plist"
launchctl bootstrap "$domain" "$plist"
MINI
```
