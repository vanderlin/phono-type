#!/bin/zsh
# Builds a self-contained, sandboxed app for the Mac App Store, shown as "Phono Type".
#
#   packaging/build_mas.sh                       # ad-hoc signed, sandboxed: for local testing
#
#   BUNDLE_ID=com.example.sayo TEAM_ID=ABCDE12345 \
#   SIGN_ID="Apple Distribution: Your Name (ABCDE12345)" \
#   PROFILE=~/Downloads/Sayo_MAS.provisionprofile \
#   INSTALLER_ID="3rd Party Mac Developer Installer: Your Name (ABCDE12345)" \
#   packaging/build_mas.sh                       # signed .app + Sayo.pkg for upload
#
# Other knobs: VENV (default <project>/.venv), VERSION, BUILD_NUMBER, KEEP_TORCH=1,
# HARDENED=1 (hardened runtime; not required for the MAS, see docs/app-store.md).
#
# Output: packaging/build/mas/Phono Type.app (and .pkg). Nothing is installed or uploaded
# unless UPLOAD=1 (see the end of this file).
# The direct-download build is still packaging/build_app.sh.
set -euo pipefail

NAME="${DISPLAY_NAME:-Phono Type}"   # bundle, menu and store name; the code stays "sayo"
EXE="PhonoType"
BUNDLE_ID="${BUNDLE_ID:-local.sayo.dictation.mas}"
VERSION="${VERSION:-0.2}"
BUILD_NUMBER="${BUILD_NUMBER:-$(date +%Y%m%d%H%M)}"
SIGN_ID="${SIGN_ID:--}"
TEAM_ID="${TEAM_ID:-}"
PROFILE="${PROFILE:-}"
INSTALLER_ID="${INSTALLER_ID:-}"
HARDENED="${HARDENED:-0}"
KEEP_TORCH="${KEEP_TORCH:-0}"

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
VENV="${VENV:-$PROJECT/.venv}"
OUT="$PROJECT/packaging/build/mas"
APP="$OUT/$NAME.app"
C="$APP/Contents"

[ -x "$VENV/bin/python" ] || (cd "$PROJECT" && uv sync --python 3.12)
PY="$VENV/bin/python"
PYHOME=$($PY -c 'import sys; print(sys.base_prefix)')
PYVER=$($PY -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')
SITE=$($PY -c 'import site; print(site.getsitepackages()[0])')
[ "$(uname -m)" = arm64 ] || { echo "MLX needs Apple silicon; build on an arm64 Mac."; exit 1; }

echo "==> Layout"
rm -rf "$APP"
mkdir -p "$C/MacOS" "$C/Helpers" "$C/Frameworks" "$C/Resources/app"
PYDST="$C/Resources/python"
STDLIB="$PYDST/lib/python$PYVER"
mkdir -p "$STDLIB"

echo "==> Python $PYVER standard library"
rsync -a --delete \
  --exclude site-packages --exclude test --exclude tests --exclude idlelib \
  --exclude tkinter --exclude turtledemo --exclude ensurepip --exclude __pycache__ \
  --exclude 'config-*' --exclude 'lib-dynload/_tkinter*' \
  "$PYHOME/lib/python$PYVER/" "$STDLIB/"
cp "$PYHOME/lib/libpython$PYVER.dylib" "$C/Frameworks/"
chmod u+w "$C/Frameworks/libpython$PYVER.dylib"
install_name_tool -id "@rpath/libpython$PYVER.dylib" "$C/Frameworks/libpython$PYVER.dylib"

echo "==> site-packages"
EXCL=(--exclude __pycache__ --exclude '*.pth' --exclude '_editable_impl_*'
      --exclude 'pip' --exclude 'pip-*' --exclude 'setuptools' --exclude 'setuptools-*'
      --exclude '_distutils_hack' --exclude 'sayo-*.dist-info' --exclude '*.dist-info/RECORD'
      --exclude 'tests' --exclude 'test' --exclude '*.a' --exclude 'include')
if [ "$KEEP_TORCH" != 1 ]; then
  # torch (~570 MB) + friends are only probed for by transformers/scipy, not used by Sayo.
  EXCL+=(--exclude 'torch' --exclude 'torch-*' --exclude 'torchgen' --exclude 'functorch'
         --exclude 'sympy' --exclude 'sympy-*' --exclude 'networkx' --exclude 'networkx-*'
         --exclude 'mpmath' --exclude 'mpmath-*')
fi
rsync -a --delete "${EXCL[@]}" "$SITE/" "$STDLIB/site-packages/"
# Data files must not stay writable/executable by accident; Mach-O keeps its +x.
chmod -R u+w,go-w "$PYDST"

echo "==> App code"
rsync -a --delete --exclude __pycache__ "$PROJECT/sayo" "$C/Resources/app/"
# The dashboard's visible name (the Python side gets SAYO_DISPLAY_NAME from the launcher).
sed -i '' "s/Sayo/$NAME/g" "$C/Resources/app/sayo/ui/index.html"

echo "==> Precompile (unchecked-hash .pyc: valid regardless of file times, never rewritten)"
"$PY" -I -m compileall -q -j0 --invalidation-mode unchecked-hash "$PYDST/lib" "$C/Resources/app" >/dev/null || true

echo "==> Launchers"
CFLAGS=(-O2 -arch arm64 -mmacosx-version-min=14.0 -I"$PYHOME/include/python$PYVER"
        -L"$C/Frameworks" -lpython$PYVER -Wl,-rpath,@executable_path/../Frameworks
        -DBUNDLED -DBUNDLE_ID="\"$BUNDLE_ID\"" -DDISPLAY_NAME="\"$NAME\"")
clang "${CFLAGS[@]}" -o "$C/MacOS/$EXE" "$PROJECT/packaging/launcher.c"
clang "${CFLAGS[@]}" -DINTERPRETER_ONLY -o "$C/Helpers/sayo-python" "$PROJECT/packaging/launcher.c"

echo "==> Apple speech / Intelligence helper (precompiled; App Review forbids compiling at runtime)"
# Needs macOS 26 (SpeechAnalyzer, Foundation Models). On older systems it won't start and
# the app reports the Apple engines as unavailable; everything else works.
xcrun swiftc -O -parse-as-library -target arm64-apple-macos26.0 \
  "$PROJECT/packaging/sayo_apple.swift" -o "$C/Helpers/sayo-apple"

echo "==> Icon (asset catalog: App Store Connect and TestFlight read AppIcon from Assets.car)"
ICONDIR="$OUT/icon"; rm -rf "$ICONDIR"; mkdir -p "$ICONDIR"
(cd "$PROJECT" && "$PY" -c "from sayo import brand; brand.render_icon_png('$ICONDIR/icon_1024.png')")
SET="$ICONDIR/Assets.xcassets/AppIcon.appiconset"; mkdir -p "$SET"
IMAGES=""
for s in 16 32 128 256 512; do
  sips -z $s $s "$ICONDIR/icon_1024.png" --out "$SET/icon_${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) "$ICONDIR/icon_1024.png" --out "$SET/icon_${s}@2x.png" >/dev/null
  IMAGES+="{\"idiom\":\"mac\",\"size\":\"${s}x${s}\",\"scale\":\"1x\",\"filename\":\"icon_${s}.png\"},"
  IMAGES+="{\"idiom\":\"mac\",\"size\":\"${s}x${s}\",\"scale\":\"2x\",\"filename\":\"icon_${s}@2x.png\"},"
done
printf '{"images":[%s],"info":{"version":1,"author":"xcode"}}' "${IMAGES%,}" > "$SET/Contents.json"
printf '{"info":{"version":1,"author":"xcode"}}' > "$ICONDIR/Assets.xcassets/Contents.json"
xcrun actool "$ICONDIR/Assets.xcassets" --compile "$C/Resources" --platform macosx \
  --minimum-deployment-target 14.0 --app-icon AppIcon --output-format human-readable-text \
  --output-partial-info-plist "$ICONDIR/partial.plist" >/dev/null
[ -f "$C/Resources/Assets.car" ] && [ -f "$C/Resources/AppIcon.icns" ] || { echo "actool produced no icon"; exit 1; }

echo "==> Info.plist"
cat > "$C/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>$NAME</string>
  <key>CFBundleDisplayName</key><string>$NAME</string>
  <key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
  <key>CFBundleExecutable</key><string>$EXE</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundleIconName</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>CFBundleVersion</key><string>$BUILD_NUMBER</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleSupportedPlatforms</key><array><string>MacOSX</string></array>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSArchitecturePriority</key><array><string>arm64</string></array>
  <key>LSRequiresNativeExecution</key><true/>
  <key>LSUIElement</key><true/>
  <key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSHumanReadableCopyright</key><string>© $(date +%Y) Todd Vanderlin</string>
  <key>ITSAppUsesNonExemptEncryption</key><false/>
  <key>NSMicrophoneUsageDescription</key><string>$NAME listens only while you hold your dictation shortcut.</string>
  <key>NSSpeechRecognitionUsageDescription</key><string>$NAME can use Apple's on-device speech recognition if you choose it in Settings.</string>
</dict></plist>
PLIST
printf 'APPL????' > "$C/PkgInfo"

echo "==> Sign ($SIGN_ID)"
[ -n "$PROFILE" ] && cp "$PROFILE" "$C/embedded.provisionprofile"
ENT="$OUT/main.entitlements"
cp "$PROJECT/packaging/Sayo-MAS.entitlements" "$ENT"
if [ -n "$TEAM_ID" ]; then
  /usr/libexec/PlistBuddy -c "Add :com.apple.application-identifier string $TEAM_ID.$BUNDLE_ID" "$ENT"
  /usr/libexec/PlistBuddy -c "Add :com.apple.developer.team-identifier string $TEAM_ID" "$ENT"
fi
OPTS=(--force --sign "$SIGN_ID")
if [ "$HARDENED" = 1 ]; then
  OPTS+=(--options runtime)
  # numba (word timestamps in mlx_whisper) writes then executes machine code.
  /usr/libexec/PlistBuddy -c "Add :com.apple.security.cs.allow-unsigned-executable-memory bool true" "$ENT"
fi
[ "$SIGN_ID" != "-" ] && OPTS+=(--timestamp=none)

# Inside-out: every nested Mach-O first (no entitlements), then the helper, then the app.
find "$C/Resources" "$C/Frameworks" -type f \( -name '*.so' -o -name '*.dylib' -o -perm -u+x \) -print0 |
  while IFS= read -r -d '' f; do
    if file -b "$f" | grep -q 'Mach-O'; then echo "$f"; fi
  done > "$OUT/macho.txt"
echo "   $(wc -l < "$OUT/macho.txt" | tr -d ' ') nested Mach-O files"
tr '\n' '\0' < "$OUT/macho.txt" | xargs -0 -n 50 -P 8 codesign "${OPTS[@]}" >/dev/null 2>&1
codesign "${OPTS[@]}" --entitlements "$PROJECT/packaging/Sayo-helper.entitlements" "$C/Helpers/sayo-python"
codesign "${OPTS[@]}" --entitlements "$PROJECT/packaging/Sayo-helper.entitlements" "$C/Helpers/sayo-apple"
codesign "${OPTS[@]}" --entitlements "$ENT" "$APP"
codesign --verify --strict --deep "$APP"
echo "   signature OK"

if [ -n "$INSTALLER_ID" ]; then
  echo "==> Package"
  productbuild --component "$APP" /Applications --sign "$INSTALLER_ID" "$OUT/$NAME.pkg"
  echo "Built $OUT/$NAME.pkg — upload it with Transporter."
fi

# UPLOAD=1: wrap the signed app in an .xcarchive and hand it to xcodebuild, which uploads
# to App Store Connect with the account signed in to Xcode (no password here). Needs
# TEAM_ID, PROFILE_NAME (the profile's name in the developer portal) and an App Store
# Connect app record for BUNDLE_ID.
if [ "${UPLOAD:-0}" = 1 ]; then
  : "${TEAM_ID:?}" "${PROFILE_NAME:?set PROFILE_NAME to the provisioning profile name}"
  echo "==> Archive + upload"
  if [ -n "$PROFILE" ]; then
    UUID=$(security cms -D -i "$PROFILE" | plutil -extract UUID raw -)
    mkdir -p "$HOME/Library/Developer/Xcode/UserData/Provisioning Profiles"
    cp "$PROFILE" "$HOME/Library/Developer/Xcode/UserData/Provisioning Profiles/$UUID.provisionprofile"
  fi
  ARCH="$OUT/$NAME.xcarchive"
  rm -rf "$ARCH"; mkdir -p "$ARCH/Products/Applications"
  ditto "$APP" "$ARCH/Products/Applications/$NAME.app"
  cat > "$ARCH/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>ApplicationProperties</key><dict>
    <key>ApplicationPath</key><string>Applications/$NAME.app</string>
    <key>Architectures</key><array><string>arm64</string></array>
    <key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
    <key>CFBundleShortVersionString</key><string>$VERSION</string>
    <key>CFBundleVersion</key><string>$BUILD_NUMBER</string>
    <key>SigningIdentity</key><string>$SIGN_ID</string>
    <key>Team</key><string>$TEAM_ID</string>
  </dict>
  <key>ArchiveVersion</key><integer>2</integer>
  <key>CreationDate</key><date>$(date -u +%Y-%m-%dT%H:%M:%SZ)</date>
  <key>Name</key><string>$NAME</string>
  <key>SchemeName</key><string>$NAME</string>
</dict></plist>
PLIST
  cat > "$OUT/ExportOptions.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>method</key><string>app-store-connect</string>
  <key>destination</key><string>${DESTINATION:-upload}</string>
  <key>teamID</key><string>$TEAM_ID</string>
  <key>signingStyle</key><string>manual</string>
  <key>signingCertificate</key><string>Apple Distribution</string>
  <key>installerSigningCertificate</key><string>3rd Party Mac Developer Installer</string>
  <key>provisioningProfiles</key><dict><key>$BUNDLE_ID</key><string>$PROFILE_NAME</string></dict>
  <key>uploadSymbols</key><false/>
  <key>manageAppVersionAndBuildNumber</key><false/>
</dict></plist>
PLIST
  rm -rf "$OUT/export"
  xcodebuild -exportArchive -archivePath "$ARCH" -exportPath "$OUT/export" \
    -exportOptionsPlist "$OUT/ExportOptions.plist" -allowProvisioningUpdates
fi
du -sh "$APP" | awk '{print "Built '"$APP"' ("$1")"}'
