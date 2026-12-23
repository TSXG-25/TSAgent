#!/bin/bash
set -eu
cd "$(dirname "$0")"
export PATH="/opt/homebrew/opt/node@22/bin:$PATH"
node -e 'if (Number(process.versions.node.split(".")[0])<22) throw Error("Requires Node 22+")'
mkdir -p results
report(){
  node report.mjs
  /usr/bin/ditto -c -k results Aelia-Mini-Skydive-Lantern-AB-results.zip
}
if [[ ${1:-} = report ]]; then report; exit; fi
shasum -a 256 -c SHA256SUMS
for name in OpenSkydiveOverlay Lantern; do
  chmod +x "$name.app/Contents/MacOS/$name"
  codesign --verify --strict "$name.app"
done
trap report EXIT
for mode in on off; do
  if [[ -f results/$mode/result.json ]]; then continue; fi
  echo "Skydive thinking=$mode"
  /usr/bin/caffeinate -di node play.mjs "$mode" || { rc=$?; if [[ $rc != 2 ]]; then exit "$rc"; fi; }
done
