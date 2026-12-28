#!/bin/bash
# Launch Studio against the resident Mac mini service. No local Python sidecar.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
. ./scripts/desktop-launch.sh
cd apps/desktop
case "${1:-}" in
  --check) ;;
  "")
    command -v cargo >/dev/null && [[ -x node_modules/.bin/tauri ]] || {
      echo '需要 Rust 和 Studio 依赖，请在 apps/desktop 执行 npm ci' >&2
      exit 1
    }
    if nc -z 127.0.0.1 4174; then
      echo 'Mini 模式的前端端口 4174 已占用，请检查是否已打开。' >&2
      exit 1
    fi ;;
  *) echo "Usage: $0 [--check]" >&2; exit 2 ;;
esac
command -v node >/dev/null || { echo '需要 Node.js 22.12+' >&2; exit 1; }

export TSAGENT_MINI_SOCKET="$tmp/rpc"
forward="$TSAGENT_MINI_SOCKET:127.0.0.1:8765"
open_mini_tunnel "$forward"

export VITE_TSAGENT_TENANT_ID=tenant-local VITE_TSAGENT_USER_ID=user-local
echo 'SSH 已连接，正在检查 Mini 后端…'
node scripts/mini-bridge.mjs --check
if [[ "${1:-}" == --check ]]; then exit 0; fi

export VITE_AGENT_SERVICE_MODE=local VITE_TSAGENT_SIDECAR_CWD="$PWD"
export VITE_TSAGENT_SIDECAR_CMD="$(command -v node)" VITE_TSAGENT_SIDECAR_ARGS=scripts/mini-bridge.mjs
echo '保持此终端开启。退出 Mini 工作台后连接会自动关闭。'
watch_mini_tunnel "$forward"
run_desktop ./node_modules/.bin/tauri dev --no-watch --config '{
  "build": {
    "devUrl": "http://127.0.0.1:4174",
    "beforeDevCommand": "npm run dev -- --mode mini --host 127.0.0.1 --port 4174 --strictPort"
  }
}'
