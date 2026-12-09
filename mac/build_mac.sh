#!/usr/bin/env bash
# Costruisce Omissis.app e Omissis.dmg (Apple Silicon) con un Python autonomo dentro l'app.
# Uso: mac/build_mac.sh <python-standalone.tar.gz> <versione>
set -euo pipefail
PYTGZ="$1"; VERSION="${2:-0.0.0}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/dist"; APP="$OUT/Omissis.app"
rm -rf "$OUT"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

# 1. Python autonomo (non usa quello del sistema)
tar xzf "$PYTGZ" -C "$APP/Contents/Resources"            # crea Resources/python
PY="$APP/Contents/Resources/python/bin/python3"
"$PY" -m pip install --no-cache-dir --upgrade pip
"$PY" -m pip install --no-cache-dir torch "gliner==0.2.30" "transformers==5.22.2" pyyaml pypdf cryptography rumps

# 2. codice dell'app
mkdir -p "$APP/Contents/Resources/app"
cp -R "$ROOT/app/omissis" "$APP/Contents/Resources/app/"
cp "$ROOT/app/tassonomia_studi_professionali_v0.1.yaml" "$APP/Contents/Resources/app/"
test -s "$APP/Contents/Resources/app/omissis/models_token" || { echo "Manca models_token"; exit 1; }

# 3. pulizia (meno peso)
find "$APP/Contents/Resources" -name "__pycache__" -type d -prune -exec rm -rf {} +
find "$APP/Contents/Resources/python/lib" -type d \( -name tests -o -name test \) -path "*site-packages*" -prune -exec rm -rf {} + || true
rm -rf "$APP/Contents/Resources/python/include" "$APP/Contents/Resources/python/share"

# 4. avvio e Info.plist
cat > "$APP/Contents/MacOS/Omissis" <<'SH'
#!/bin/bash
R="$(cd "$(dirname "$0")/../Resources" && pwd)"
export PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1
cd "$R/app"
exec "$R/python/bin/python3" -m omissis.macapp >>"$HOME/Library/Logs/Omissis.log" 2>&1
SH
chmod +x "$APP/Contents/MacOS/Omissis"
sed "s/__VERSION__/$VERSION/g" "$ROOT/mac/Info.plist" > "$APP/Contents/Info.plist"

# 5. firma ad hoc (necessaria su Apple Silicon; non sostituisce la firma Apple Developer)
codesign --force --deep --sign - "$APP"

# 6. dmg con collegamento ad Applicazioni
STAGE="$OUT/dmg"; mkdir -p "$STAGE"; cp -R "$APP" "$STAGE/"; ln -s /Applications "$STAGE/Applicazioni"
hdiutil create -volname "Omissis" -srcfolder "$STAGE" -ov -format UDZO "$OUT/Omissis-$VERSION.dmg"
rm -rf "$STAGE"
du -sh "$APP" "$OUT/Omissis-$VERSION.dmg"
