#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$APP_DIR/.." && pwd)"
BUNDLE_DIR="$ROOT_DIR/dist/CrateForge.app"
CONTENTS_DIR="$BUNDLE_DIR/Contents"
MACOS_DIR="$CONTENTS_DIR/MacOS"
RESOURCES_DIR="$CONTENTS_DIR/Resources"

echo "[1/5] Building CrateForge production frontend (tsc + vite build)..."
cd "$APP_DIR"
npm run build

echo "[2/5] Creating macOS .app bundle structure and embedding portable runtime at $BUNDLE_DIR..."
rm -rf "$BUNDLE_DIR"
mkdir -p "$MACOS_DIR" "$RESOURCES_DIR"

ICON_SRC="$APP_DIR/src-tauri/icons/AppIcon.icns"
if [[ ! -f "$ICON_SRC" ]]; then
    echo "Error: Missing app icon at $ICON_SRC" >&2
    exit 1
fi
cp "$ICON_SRC" "$RESOURCES_DIR/AppIcon.icns"

RUNTIME_DIR="$RESOURCES_DIR/runtime"
mkdir -p "$RUNTIME_DIR/engine" "$RUNTIME_DIR/core" "$RUNTIME_DIR/db" "$RUNTIME_DIR/app" "$RUNTIME_DIR/vendor"

# Bundle engine Python modules (never copy venv or caches)
for f in "$ROOT_DIR"/engine/*.py; do
    if [[ -f "$f" ]]; then
        cp "$f" "$RUNTIME_DIR/engine/"
    fi
done

# Bundle core Python modules
CORE_FILES=(
    "__init__.py"
    "audio_vetter.py"
    "backup_manager.py"
    "cloud_sync.py"
    "crate_synthesizer.py"
    "file_router.py"
    "genre_suggester.py"
    "serato_crate.py"
    "serato_sync.py"
    "streaming_adapter.py"
    "taxonomy.py"
)
for fname in "${CORE_FILES[@]}"; do
    if [[ ! -f "$ROOT_DIR/core/$fname" ]]; then
        echo "Error: Missing required core module at $ROOT_DIR/core/$fname" >&2
        exit 1
    fi
    cp "$ROOT_DIR/core/$fname" "$RUNTIME_DIR/core/$fname"
done

# Bundle clean DB schema and modules only (never copy personal DBs, configs, or tokens)
DB_FILES=(
    "__init__.py"
    "database.py"
    "vector_memory.py"
    "schema.sql"
)
for fname in "${DB_FILES[@]}"; do
    if [[ ! -f "$ROOT_DIR/db/$fname" ]]; then
        echo "Error: Missing required db file at $ROOT_DIR/db/$fname" >&2
        exit 1
    fi
    cp "$ROOT_DIR/db/$fname" "$RUNTIME_DIR/db/$fname"
done

# Bundle production frontend build
if [[ ! -d "$APP_DIR/dist" ]]; then
    echo "Error: Missing built frontend at $APP_DIR/dist" >&2
    exit 1
fi
rm -rf "$RUNTIME_DIR/app/dist"
cp -R "$APP_DIR/dist" "$RUNTIME_DIR/app/dist"

# Bundle mutagen from engine venv into vendor/mutagen
MUTAGEN_SRC=""
for cand in "$ROOT_DIR"/engine/venv/lib/python*/site-packages/mutagen; do
    if [[ -d "$cand" ]]; then
        MUTAGEN_SRC="$cand"
        break
    fi
done
if [[ -z "$MUTAGEN_SRC" ]]; then
    echo "Error: Could not locate mutagen in $ROOT_DIR/engine/venv/lib/python*/site-packages/mutagen" >&2
    exit 1
fi
rm -rf "$RUNTIME_DIR/vendor/mutagen"
cp -R "$MUTAGEN_SRC" "$RUNTIME_DIR/vendor/mutagen"
find "$RUNTIME_DIR" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true

cat > "$CONTENTS_DIR/Info.plist" << 'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>en</string>
    <key>CFBundleDisplayName</key>
    <string>CrateForge</string>
    <key>CFBundleExecutable</key>
    <string>CrateForge</string>
    <key>CFBundleIconFile</key>
    <string>AppIcon</string>
    <key>CFBundleIdentifier</key>
    <string>com.crateforge.dj.engine</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>CrateForge</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>1.0.0</string>
    <key>CFBundleVersion</key>
    <string>1</string>
    <key>LSMinimumSystemVersion</key>
    <string>12.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSAppTransportSecurity</key>
    <dict>
        <key>NSAllowsLocalNetworking</key>
        <true/>
        <key>NSAllowsArbitraryLoads</key>
        <true/>
    </dict>
</dict>
</plist>
EOF

echo "[3/5] Compiling native macOS AppKit + WebKit binary via swiftc..."
/usr/bin/swiftc -O \
    -framework Cocoa \
    -framework WebKit \
    "$APP_DIR/src-tauri/macos_shell.swift" \
    -o "$MACOS_DIR/CrateForge"

chmod +x "$MACOS_DIR/CrateForge"
/usr/bin/codesign --force --deep --sign - "$BUNDLE_DIR"
touch "$BUNDLE_DIR"
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$BUNDLE_DIR" >/dev/null 2>&1 || true

echo "[4/5] Installing CrateForge.app..."
LSREGISTER="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
INSTALLED_APP=""
if [[ -w /Applications && ( ! -e /Applications/CrateForge.app || -w /Applications/CrateForge.app ) ]]; then
    rm -rf /Applications/CrateForge.app
    cp -R "$BUNDLE_DIR" /Applications/CrateForge.app
    touch /Applications/CrateForge.app
    "$LSREGISTER" -f /Applications/CrateForge.app >/dev/null 2>&1 || true
    INSTALLED_APP="/Applications/CrateForge.app"
    echo "Installed to $INSTALLED_APP"
else
    mkdir -p "$HOME/Applications"
    rm -rf "$HOME/Applications/CrateForge.app"
    cp -R "$BUNDLE_DIR" "$HOME/Applications/CrateForge.app"
    touch "$HOME/Applications/CrateForge.app"
    "$LSREGISTER" -f "$HOME/Applications/CrateForge.app" >/dev/null 2>&1 || true
    INSTALLED_APP="$HOME/Applications/CrateForge.app"
    echo "Installed to $INSTALLED_APP"
fi

echo "[5/5] Creating shareable CrateForge-macOS.zip and CrateForge-Installer.dmg..."
ZIP_PATH="$ROOT_DIR/dist/CrateForge-macOS.zip"
DMG_PATH="$ROOT_DIR/dist/CrateForge-Installer.dmg"
rm -f "$ZIP_PATH" "$DMG_PATH"
/usr/bin/ditto -c -k --sequesterRsrc --keepParent "$BUNDLE_DIR" "$ZIP_PATH"

DMG_STAGE="$(mktemp -d "${TMPDIR:-/tmp}/crateforge-dmg.XXXXXX")"
cleanup_dmg_stage() {
    rm -rf "$DMG_STAGE"
}
trap cleanup_dmg_stage EXIT
cp -R "$BUNDLE_DIR" "$DMG_STAGE/CrateForge.app"
ln -s /Applications "$DMG_STAGE/Applications"
/usr/bin/hdiutil create -volname "CrateForge" -srcfolder "$DMG_STAGE" -ov -format UDZO "$DMG_PATH"
rm -rf "$DMG_STAGE"
trap - EXIT

echo "Done! Standalone macOS bundle and distributables ready at:"
echo "  - $BUNDLE_DIR"
echo "  - $INSTALLED_APP"
echo "  - $ZIP_PATH"
echo "  - $DMG_PATH"
