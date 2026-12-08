#!/bin/zsh
# Builds ~/Applications/Phono Type.app (formerly Sayo.app): a native launcher that embeds this project's Python.
set -e
NAME="Phono Type"
EXE="PhonoType"
BUNDLE_ID="local.sayo.dictation"
PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$HOME/Applications/$NAME.app"
cd "$PROJECT"
[ -x .venv/bin/python ] || uv sync --python 3.12

PY=.venv/bin/python
PYHOME=$($PY -c 'import sys; print(sys.base_prefix)')
PYVER=$($PY -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')
SITE=$($PY -c 'import site; print(site.getsitepackages()[0])')

BUILD="$PROJECT/packaging/build"
mkdir -p "$BUILD"
# Icon
$PY -c "from sayo import brand; brand.render_icon_png('$BUILD/icon_1024.png')"
ICONSET="$BUILD/$NAME.iconset"; rm -rf "$ICONSET"; mkdir -p "$ICONSET"
for s in 16 32 128 256 512; do
  sips -z $s $s "$BUILD/icon_1024.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) "$BUILD/icon_1024.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$BUILD/$NAME.icns"

rm -rf "$APP"
# Same bundle id as before the rename: drop the old copy so Spotlight and the Dock don't show two.
[ -f "$HOME/Applications/Sayo.app/Contents/MacOS/Sayo" ] && rm -rf "$HOME/Applications/Sayo.app"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
clang -O2 -o "$APP/Contents/MacOS/$EXE" packaging/launcher.c \
  -I"$PYHOME/include/python$PYVER" -L"$PYHOME/lib" -lpython$PYVER -Wl,-rpath,"$PYHOME/lib" \
  -DPROJECT_DIR="\"$PROJECT\"" -DPYTHON_HOME="\"$PYHOME\"" -DSITE_PACKAGES="\"$SITE\""
cp "$BUILD/$NAME.icns" "$APP/Contents/Resources/$NAME.icns"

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
  <key>CFBundleVersion</key><string>2</string>
  <key>CFBundleShortVersionString</key><string>0.2</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSUIElement</key><true/>
  <key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>$NAME listens only while you hold your dictation shortcut.</string>
</dict></plist>
PLIST
codesign --force --sign - "$APP"
touch "$APP"
echo "Built $APP"
