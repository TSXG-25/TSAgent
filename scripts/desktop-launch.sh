# Shared by the two Finder launchers. They don't inherit an interactive zsh.
export PATH="$HOME/.cargo/bin:/opt/homebrew/opt/node@22/bin:/opt/homebrew/opt/node@24/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
export NVM_DIR="${NVM_DIR:-$HOME/.nvm}"
if [[ -x "${NVM_BIN:-$NVM_DIR/current/bin}/node" ]]; then
  PATH="${NVM_BIN:-$NVM_DIR/current/bin}:$PATH"
elif [[ -s "$NVM_DIR/nvm.sh" ]]; then
  # Resolve NVM aliases locally, without running shell profiles or installing Node.
  . "$NVM_DIR/nvm.sh" --no-use
  if node_path=$(nvm which default 2>/dev/null); then
    PATH="${node_path%/*}:$PATH"
  fi
fi

target="${TSAGENT_MINI_SSH_HOST:-aelia-mini}"
tmp=$(mktemp -d /tmp/tsagent.XXXXXXXX)
tunnel_watcher_pid=
desktop_pid=
cleanup() {
  trap '' INT TERM
  if [[ -n "$tunnel_watcher_pid" ]]; then
    kill "$tunnel_watcher_pid" 2>/dev/null || true
    wait "$tunnel_watcher_pid" 2>/dev/null || true
  fi
  if [[ -S "$tmp/control" ]]; then
    timeout -k 1 3 ssh -S "$tmp/control" -O exit "$target" 2>/dev/null || true
  fi
  if [[ -n "$desktop_pid" ]]; then
    kill "$desktop_pid" 2>/dev/null || true
    wait "$desktop_pid" 2>/dev/null || true
  fi
  rm -rf -- "$tmp"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# wait is interruptible by TERM even when the desktop process is still running.
run_desktop() {
  "$@" <&0 &
  desktop_pid=$!
  wait "$desktop_pid"
  desktop_pid=
}

connect_mini_tunnel() {
  if [[ ! -S "${SSH_AUTH_SOCK:-}" && -x /bin/launchctl ]]; then
    export SSH_AUTH_SOCK="$(/bin/launchctl getenv SSH_AUTH_SOCK)"
  fi
  # ConnectTimeout covers the handshake, not an unresponsive authentication agent.
  timeout -k 2 15 ssh -M -S "$tmp/control" -fNT \
    -o BatchMode=yes -o ConnectTimeout="$2" -o ExitOnForwardFailure=yes \
    -o ServerAliveInterval="$3" -o ServerAliveCountMax=3 \
    -o StrictHostKeyChecking=yes -L "$1" "$target"
}

open_mini_tunnel() {
  echo "正在连接 Mac mini（${target}）…"
  connect_mini_tunnel "$1" 12 20 || {
    local status=$?
    case "$status" in
      124|137) echo "SSH 连接超时，请检查 Tailscale 和 SSH 代理。" >&2 ;;
      *) echo "SSH 隧道建立失败。若提示 Permission denied，请在终端用 ssh-add --apple-use-keychain ~/.ssh/id_ed25519 解锁密钥。" >&2 ;;
    esac
    return "$status"
  }
}

# Sleep in an interruptible wait so closing Studio never waits out the backoff.
tunnel_sleep() {
  sleep "$1" &
  sleeping=$!
  wait "$sleeping"
  sleeping=
}

watch_mini_tunnel() {
  local forward=$1 endpoint=${1%%:*} delay sleeping=
  {
    trap '
      if [[ -n "$sleeping" ]]; then
        kill "$sleeping" 2>/dev/null || true
        wait "$sleeping" 2>/dev/null || true
      fi
      exit 0
    ' TERM
    while true; do
      tunnel_sleep 4
      if timeout -k 1 3 ssh -S "$tmp/control" -O check "$target" &>/dev/null; then
        continue
      fi
      echo "[$(date +%T)] SSH 隧道已断开，正在重连…" >&2
      delay=2
      while true; do
        tunnel_sleep "$delay"
        rm -f -- "$tmp/control"
        if [[ "$endpoint" == /* ]]; then rm -f -- "$endpoint"; fi
        if connect_mini_tunnel "$forward" 10 15 2>/dev/null; then
          echo "[$(date +%T)] SSH 隧道已恢复。" >&2
          break
        fi
        if [[ $delay == 2 ]]; then delay=5; else delay=10; fi
      done
    done
  } &
  tunnel_watcher_pid=$!
}
