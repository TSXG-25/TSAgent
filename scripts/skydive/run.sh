#!/bin/bash
set -eu
cd "$(dirname "$0")"
export PATH="/opt/homebrew/opt/node@22/bin:$PATH"
node -e 'if (Number(process.versions.node.split(".")[0]) < 22) throw Error("Requires Node >= 22")'
for name in OpenSkydiveOverlay FixtureApp; do
  chmod +x "$name.app/Contents/MacOS/$name"
  codesign --verify --strict "$name.app"
done
case "${1:-trial}" in
  trial|interactive) exec node mini.mjs "${1:-trial}" ;;
  *) echo 'bash run.sh [trial|interactive]' >&2; exit 2 ;;
esac
