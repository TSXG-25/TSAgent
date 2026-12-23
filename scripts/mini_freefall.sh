#!/bin/bash
# Source build for an isolated Mini trial. No global installation, model download or app auto-start.
set -eu
revision=4ddb9ab5ba59b7576f63ae4d8a7423344bd25bee
src="${FREEFALL_ROOT:?Set FREEFALL_ROOT to the dedicated build directory}"
port="${FREEFALL_PORT:?Set FREEFALL_PORT to the trial control port}"
[ "$port" = 18765 ] || { echo "Use trial port 18765" >&2; exit 2; }
export FREEFALL_OPENAI_COMPATIBLE_BASE_URL=http://127.0.0.1:18084/v1
[ "${TSAGENT_QWEN_PORT:?}" = 18084 ] || exit 2
case "$1" in
  project)
    # Keep the capture binary in the same user-authorized shell as the 4C trial.
    # A worker spawned by Python lost its screen-recording grant on the Mini.
    python -m evals.aelia.lantern.phase4f_v2 &
    driver=$!
    unset DEEPSEEK_API_KEY OGROUTER_API_KEY
    trap 'touch mini-v2/STOP' INT TERM
    while kill -0 "$driver" 2>/dev/null; do
      for label in original v1 v2; do
        folder="$PWD/mini-v2/$label"
        if [ -f "$folder/client-ready" ] && [ ! -e "$folder/client-start" ]; then
          ROOT="$folder" bash "$0" client || echo "Client exited for $label; see doctor.log"
        fi
      done
      sleep 1
    done
    wait "$driver"
    ;;
  install)
    [ "$(uname -s)-$(uname -m)" = Darwin-arm64 ]
    xcrun --find swift
    python -c 'import sys; assert sys.version_info >= (3,11)'
    mkdir "$src"
    git -C "$src" init -q
    git -C "$src" fetch --depth=1 https://github.com/walidboulanouar/freefall.git "$revision"
    git -C "$src" checkout -q --detach FETCH_HEAD
    [ "$(git -C "$src" rev-parse HEAD)" = "$revision" ]
    python -m venv "$src/.venv"
    "$src/.venv/bin/python" -m pip install "$src"
    "$src/.venv/bin/freefall" --version
    (cd "$src/app" && swift build -c release --product freefall-client
     mkdir -p build
     cp "$(swift build -c release --show-bin-path)/freefall-client" build/freefall-client
     codesign --force --options runtime --sign - build/freefall-client)
    target="$src/AeliaTrial.app/Contents"
    mkdir -p "$target/MacOS"
    swiftc scripts/AeliaTrial.swift -o "$target/MacOS/AeliaTrial"
    cat > "$target/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>AeliaTrial</string>
<key>CFBundleName</key><string>AeliaTrial</string>
<key>CFBundleIdentifier</key><string>local.tsagent.AeliaTrial</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>1</string>
</dict></plist>
PLIST
    codesign --force --sign - "$src/AeliaTrial.app"
    "$src/app/build/freefall-client" doctor
    ;;
  serve)
    exec env -i HOME="$HOME" PATH="$PATH" LANG=en_US.UTF-8 FREEFALL_PORT="$port" \
      FREEFALL_OPENAI_COMPATIBLE_BASE_URL="$FREEFALL_OPENAI_COMPATIBLE_BASE_URL" \
      FREEFALL_MAX_TURNS=240 FREEFALL_MAX_SECONDS=5400 FREEFALL_APP_NOTES=false \
      FREEFALL_DATA_DIR="${ROOT:?}/freefall/data" \
      "$src/.venv/bin/python" scripts/lantern_freefall.py "$ROOT" "${SHA:?}" serve --runs-dir "$ROOT/freefall/runs" --host 127.0.0.1 --port "$port" \
      --provider openai-compatible:sc117-qwen4-35b --decider local
    ;;
  window)
    if pgrep -x AeliaTrial >/dev/null; then echo "AeliaTrial already running" >&2; exit 2; fi
    page=$(python -m evals.aelia.lantern.run "${ROOT:?}" --sha256 "${SHA:?}" --engine freefall --prepare)
    test -f "$page"
    exec "$src/AeliaTrial.app/Contents/MacOS/AeliaTrial" "$page"
    ;;
  client)
    # Run as a separate v2-style shell job from the authorized launch context.
    # Do not spawn this from the detached Python worker.
    : "${ROOT:?}"
    mkdir "$ROOT/client-start"
    trap 'echo "$?" > "$ROOT/client.exit"' EXIT
    client="$src/app/build/freefall-client"
    "$client" doctor > "$ROOT/doctor.log" 2>&1
    # Freefall 0.2.0 prints MISS but still exits successfully. Mic is unused.
    for permission in 'Screen Recording' 'Accessibility' 'Post events' 'Listen to input'; do
      if ! grep -Eq "^ok[[:space:]]+$permission([[:space:]]|$)" "$ROOT/doctor.log"; then
        echo "$permission" >> "$ROOT/missing-permissions.txt"
      fi
    done
    if [ -f "$ROOT/missing-permissions.txt" ]; then
      cat "$ROOT/missing-permissions.txt" >&2
      exit 3
    fi
    [ ! -e "$ROOT/STOP" ] || exit 4
    [ "$(pgrep -x AeliaTrial | wc -l)" -eq 1 ] || { echo "Expected one AeliaTrial" >&2; exit 2; }
    "$client" connect --brain "ws://127.0.0.1:$port" \
      --target-app AeliaTrial --capture app --mode background > "$ROOT/client.log" 2>&1 &
    pid=$!
    echo "$pid" > "$ROOT/client.pid.tmp"
    mv "$ROOT/client.pid.tmp" "$ROOT/client.pid"
    wait "$pid"
    ;;
  *) echo "Usage: bash scripts/mini_freefall.sh project|install|serve|window|client" >&2; exit 2 ;;
esac
