#!/bin/sh
set -eu
app="$1/AeliaCounter.app"
mkdir -p "$app/Contents/MacOS"
cat > "$app/Contents/Info.plist" <<'PLIST'
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>local.tsagent.AeliaCounter</string>
<key>CFBundleExecutable</key><string>AeliaCounter</string>
<key>CFBundleName</key><string>AeliaCounter</string>
<key>CFBundlePackageType</key><string>APPL</string>
</dict></plist>
PLIST
swiftc "$(dirname "$0")/AeliaCounter.swift" -o "$app/Contents/MacOS/AeliaCounter"
codesign -s - "$app"
