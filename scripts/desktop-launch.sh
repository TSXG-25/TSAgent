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
cleanup() {
  if [[ -S "$tmp/control" ]]; then
    timeout -k 1 3 ssh -S "$tmp/control" -O exit "$target" 2>/dev/null || true
  fi
  rm -rf -- "$tmp"
}
trap cleanup EXIT

open_mini_tunnel() {
  if [[ ! -S "${SSH_AUTH_SOCK:-}" && -x /bin/launchctl ]]; then
    export SSH_AUTH_SOCK="$(/bin/launchctl getenv SSH_AUTH_SOCK)"
  fi
  echo "正在连接 Mac mini（${target}）…"
  # ConnectTimeout covers the handshake, not an unresponsive authentication agent.
  timeout -k 2 15 ssh -M -S "$tmp/control" -fNT \
    -o BatchMode=yes -o ConnectTimeout=12 -o ExitOnForwardFailure=yes \
    -o ServerAliveInterval=20 -o ServerAliveCountMax=3 \
    -o StrictHostKeyChecking=yes -L "$1" "$target" || {
    local status=$?
    case "$status" in
      124|137) echo "SSH 连接超时，请检查 Tailscale 和 SSH 代理。" >&2 ;;
      *) echo "SSH 隧道建立失败。若提示 Permission denied，请在终端用 ssh-add --apple-use-keychain ~/.ssh/id_ed25519 解锁密钥。" >&2 ;;
    esac
    return "$status"
  }
}
