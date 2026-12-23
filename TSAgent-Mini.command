#!/bin/bash
# Launch Studio against the resident Mac mini service. No local Python sidecar.
set -euo pipefail
umask 077
export PATH="$HOME/.cargo/bin:/opt/homebrew/opt/node@22/bin:/opt/homebrew/opt/node@24/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
cd "$(dirname "$0")/apps/desktop"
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

target=tsxg@100.93.111.60
tmp=$(mktemp -d /tmp/tsmini.XXXXXXXX)
cleanup() {
  ssh -F /dev/null -S "$tmp/control" -O exit "$target" 2>/dev/null || true
  rm -rf -- "$tmp"
}
trap cleanup EXIT
export TSAGENT_MINI_SOCKET="$tmp/rpc"
echo '100.93.111.60 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMQqd2hLvq9QDSAGo3p543KlRdIxj7H2P3nLBzm2tWEb' > "$tmp/known_hosts"
echo '正在通过 Tailscale 连接 Mac mini。如有提示，请输入 Mini 的本机登录密码。'
ssh -F /dev/null -M -S "$tmp/control" -fNT \
  -o ConnectTimeout=12 -o ExitOnForwardFailure=yes \
  -o ServerAliveInterval=20 -o ServerAliveCountMax=3 \
  -o StrictHostKeyChecking=yes -o HostKeyAlgorithms=ssh-ed25519 \
  -o UserKnownHostsFile="$tmp/known_hosts" \
  -L "$TSAGENT_MINI_SOCKET:127.0.0.1:8765" "$target"

export VITE_TSAGENT_TENANT_ID=tenant-local VITE_TSAGENT_USER_ID=user-local
node scripts/mini-bridge.mjs --check
if [[ "${1:-}" == --check ]]; then exit 0; fi

export VITE_AGENT_SERVICE_MODE=local VITE_TSAGENT_SIDECAR_CWD="$PWD"
export VITE_TSAGENT_SIDECAR_CMD="$(command -v node)" VITE_TSAGENT_SIDECAR_ARGS=scripts/mini-bridge.mjs
echo '保持此终端开启。退出 Mini 工作台后连接会自动关闭。'
./node_modules/.bin/tauri dev --no-watch --config '{
  "build": {
    "devUrl": "http://127.0.0.1:4174",
    "beforeDevCommand": "npm run dev -- --mode mini --host 127.0.0.1 --port 4174 --strictPort"
  }
}'
