#!/bin/bash
# Studio and its sidecar run here. Only Qwen inference uses the Mini.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
. ./scripts/desktop-launch.sh
# Global npm packages belong to a specific Node version. Keep the selected Node first.
if ! command -v codex >/dev/null; then
  for bin in "$NVM_DIR"/versions/node/*/bin; do
    if [[ -x "$bin/node" && -x "$bin/codex" ]]; then
      PATH="$PATH:$bin"
      break
    fi
  done
fi
REPO_ROOT="$PWD"
python="$REPO_ROOT/.venv/bin/python"
[[ -x "$python" ]] || { echo "找不到可执行的 $python" >&2; exit 1; }
if [[ $# -eq 0 ]]; then
  command -v cargo >/dev/null && command -v node >/dev/null && [[ -x apps/desktop/node_modules/.bin/tauri ]] || {
    echo '需要 Rust、Node.js 22.12+ 和 Studio 依赖，请在 apps/desktop 执行 npm ci' >&2
    exit 1
  }
  if nc -z 127.0.0.1 4175; then
    echo '本地模式的前端端口 4175 已占用，请检查是否已打开。' >&2
    exit 1
  fi
elif [[ $# -ne 1 || "$1" != --check ]]; then
  echo "Usage: $0 [--check]" >&2
  exit 2
else
  command -v node >/dev/null && command -v codex >/dev/null || {
    echo '未找到可执行的 Node.js 或 Codex，请检查 NVM 默认版本中的安装。' >&2
    exit 1
  }
  echo 'Node.js 和 Codex 均已找到。'
fi

export NO_PROXY="127.0.0.1,localhost"
export TSAGENT_LLM_PROVIDER=llama_cpp TSAGENT_QWEN_HOST=127.0.0.1 TSAGENT_QWEN_PORT=18084
export TSAGENT_ENABLE_REME=0 TSAGENT_REME_URL=""
# Mercury's display bridge checks the Vite origin (the default is 4173).
export TSAGENT_SIDECAR_ALLOWED_ORIGINS=http://127.0.0.1:4175
export VITE_AGENT_SERVICE_MODE=local VITE_TSAGENT_TENANT_ID=tenant-local VITE_TSAGENT_USER_ID=user-local
export VITE_TSAGENT_SIDECAR_CWD="$REPO_ROOT" VITE_TSAGENT_SIDECAR_CMD="$python"
export VITE_TSAGENT_SIDECAR_ARGS="-u -m agent.service.local_sidecar"

qwen_ready() {
  curl -fs --max-time 5 "http://$TSAGENT_QWEN_HOST:$TSAGENT_QWEN_PORT/v1/models" |
    "$python" -c '
import json, sys
try:
    models = json.load(sys.stdin)["data"]
except (json.JSONDecodeError, KeyError):
    sys.exit(1)
sys.exit(not any(model["id"] == "sc117-qwen4-35b" for model in models))
'
}
owns_tunnel=0
forward=127.0.0.1:18084:127.0.0.1:18084
if ! qwen_ready; then
  open_mini_tunnel "$forward"
  owns_tunnel=1
  qwen_ready || { echo '隧道已连接，未检测到 sc117-qwen4-35b。' >&2; exit 1; }
fi

if [[ "${1:-}" == --check ]]; then
  export OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= DEEPSEEK_API_KEY= OGROUTER_API_KEY= TAVILY_API_KEY=
  HOME="$tmp" TSAGENT_RUNTIME_DB="$tmp/runtime.db" TSAGENT_WORKSPACE_ROOT="$tmp" "$python" - <<'PY'
import json, os, subprocess, sys

result = subprocess.run(
    [sys.executable, *os.environ["VITE_TSAGENT_SIDECAR_ARGS"].split()],
    input='{"id":"check","method":"health","params":{}}\n',
    text=True, stdout=subprocess.PIPE, check=True, timeout=30,
)
reply = json.loads(result.stdout)
if not (reply["ok"] and reply["result"]["status"] == "ok" and reply["result"]["service"] == "ready"):
    sys.exit("本地 sidecar 未就绪")
PY
  echo 'Local · ready · sc117-qwen4-35b'
  exit 0
fi

cd apps/desktop
if [[ $owns_tunnel == 1 ]]; then watch_mini_tunnel "$forward"; fi
run_desktop ./node_modules/.bin/tauri dev --no-watch --config '{
  "build": {
    "devUrl": "http://127.0.0.1:4175",
    "beforeDevCommand": "npm run dev -- --host 127.0.0.1 --port 4175 --strictPort"
  }
}'
