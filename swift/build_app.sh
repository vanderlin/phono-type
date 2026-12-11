#!/bin/zsh
# Builds the native Phono Type.app from this Swift package.
#
#   swift/build_app.sh                 # -> swift/build/Phono Type.app (dev build, local.sayo.dictation)
#   INSTALL=1 swift/build_app.sh       # also replaces ~/Applications/Phono Type.app
#   BUNDLE_ID=com.vanderlin.sayo ...   # App Store bundle id (signing/sandboxing not done here yet)
#
#   SIGN_IDENTITY="Apple Development: …"  # signing identity; default: your first Apple Development
#                                         # certificate, else ad hoc ("-")
#
# Signing with a real certificate keeps macOS permissions (Accessibility, Microphone) across
# rebuilds: they're tied to the certificate and bundle id. An ad hoc build is tied to its exact
# hash, so every rebuild loses them and they must be granted again.
set -euo pipefail
NAME="Phono Type"
EXE="PhonoType"
BUNDLE_ID="${BUNDLE_ID:-local.sayo.dictation}"
VERSION="${VERSION:-0.3}"
BUILD_NUMBER="${BUILD_NUMBER:-$(date +%Y%m%d%H%M)}"
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$HERE/build"
APP="$OUT/$NAME.app"
PRODUCTS="$OUT/dd/Build/Products/Release"

echo "==> Compile (xcodebuild: MLX needs its Metal library)"
(cd "$HERE" && xcodebuild -quiet -scheme PhonoType -destination 'platform=macOS,arch=arm64' -configuration Release \
  -derivedDataPath "$OUT/dd" -skipMacroValidation -skipPackagePluginValidation build)

echo "==> Bundle"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$PRODUCTS/$EXE" "$APP/Contents/MacOS/$EXE"
strip -x "$APP/Contents/MacOS/$EXE" 2>/dev/null || true
cp -R "$PRODUCTS"/*.bundle "$APP/Contents/Resources/"
cp "$HERE"/Resources/* "$APP/Contents/Resources/"
# Keep the dashboard in step with the Python app's copy.
cp "$HERE/../sayo/ui/index.html" "$APP/Contents/Resources/index.html"

echo "==> Icon"
ICONSET="$OUT/$NAME.iconset"; rm -rf "$ICONSET"; mkdir -p "$ICONSET"
"$PRODUCTS/$EXE" --render-icon "$OUT/icon_1024.png"
for s in 16 32 128 256 512; do
  sips -z $s $s "$OUT/icon_1024.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) "$OUT/icon_1024.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/$NAME.icns"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>$NAME</string>
  <key>CFBundleDisplayName</key><string>$NAME</string>
  <key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
  <key>CFBundleExecutable</key><string>$EXE</string>
  <key>CFBundleIconFile</key><string>$NAME</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleVersion</key><string>$BUILD_NUMBER</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>LSMinimumSystemVersion</key><string>26.0</string>
  <key>LSUIElement</key><true/>
  <key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>$NAME listens only while you hold your dictation shortcut.</string>
  <key>NSSpeechRecognitionUsageDescription</key><string>$NAME can use Apple's on-device speech recognizer if you pick it in Settings.</string>
</dict></plist>
PLIST
IDENTITY="${SIGN_IDENTITY:-$(security find-identity -v -p codesigning 2>/dev/null | awk -F'"' '/Apple Development/ {print $2; exit}')}"
if [ -n "$IDENTITY" ] && [ "$IDENTITY" != "-" ]; then
  echo "==> Sign ($IDENTITY)"
  codesign --force --sign "$IDENTITY" "$APP"
else
  echo "==> Sign (ad hoc: permissions reset on every rebuild; see SIGN_IDENTITY above)"
  codesign --force --sign - "$APP"
fi
echo "Built $APP ($(du -sh "$APP" | cut -f1))"

if [ "${INSTALL:-0}" = 1 ]; then
  DEST="$HOME/Applications/$NAME.app"
  if [ -d "$DEST" ] && [ ! -e "$HOME/Applications/$NAME (Python).app" ]; then
    mv "$DEST" "$HOME/Applications/$NAME (Python).app"   # keep the Python launcher to switch back
    echo "Kept the Python build as ~/Applications/$NAME (Python).app"
  fi
  rm -rf "$DEST"
  cp -R "$APP" "$DEST"
  echo "Installed $DEST"
fi
