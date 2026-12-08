#!/bin/sh
set -eu
repo_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$repo_dir"
swift build --build-system native --package-path desktop --configuration release --product CharisDesktop --jobs 2
binary_dir=$(swift build --build-system native --package-path desktop --configuration release --show-bin-path)
app_dir="$repo_dir/desktop/dist/Charis.app"
mkdir -p "$app_dir/Contents/MacOS"
cp "$binary_dir/CharisDesktop" "$app_dir/Contents/MacOS/Charis"
cat > "$app_dir/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>Charis</string>
<key>CFBundleIdentifier</key><string>org.project-charis.desktop</string>
<key>CFBundleName</key><string>Charis</string>
<key>CFBundleDisplayName</key><string>Charis</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>0.2.0</string>
<key>CFBundleVersion</key><string>2</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST
codesign --force --sign - "$app_dir"
codesign --verify --strict "$app_dir"
printf '%s\n' "$app_dir"
