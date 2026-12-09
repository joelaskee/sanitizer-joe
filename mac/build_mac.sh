#!/usr/bin/env bash
# Costruisce Omissis.app e Omissis.dmg (Apple Silicon) con un Python autonomo dentro l'app.
# Uso: mac/build_mac.sh <python-standalone.tar.gz> <versione> [marchio: srh | giachetti | ...]
set -euo pipefail
PYTGZ="$1"; VERSION="${2:-0.0.0}"; BRAND="${3:-srh}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BDIR="$ROOT/brands/$BRAND"
test -f "$BDIR/brand.json" || { echo "Marchio sconosciuto: $BRAND"; exit 1; }
NOME=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['nome'])" "$BDIR/brand.json")
BUNDLE_ID=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['bundle_id'])" "$BDIR/brand.json")
OUT="$ROOT/dist"; APP="$OUT/$NOME.app"
echo "== $NOME ($BUNDLE_ID) versione $VERSION"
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
rm -rf "$APP/Contents/Resources/app/omissis/brand"; mkdir -p "$APP/Contents/Resources/app/omissis/brand"
cp "$BDIR"/brand.json "$APP/Contents/Resources/app/omissis/brand/"
[ -f "$BDIR/logo.png" ] && cp "$BDIR/logo.png" "$APP/Contents/Resources/app/omissis/brand/"

# icona dell'app (Dock e Finder)
ICONSET="$OUT/AppIcon.iconset"; mkdir -p "$ICONSET"
for s in 16 32 128 256 512; do
  sips -z $s $s "$BDIR/icon.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) "$BDIR/icon.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"; rm -rf "$ICONSET"
test -s "$APP/Contents/Resources/app/omissis/models_token" || { echo "Manca models_token"; exit 1; }

# 3. pulizia (meno peso)
find "$APP/Contents/Resources" -name "__pycache__" -type d -prune -exec rm -rf {} +
find "$APP/Contents/Resources/python/lib" -type d \( -name tests -o -name test \) -path "*site-packages*" -prune -exec rm -rf {} + || true
rm -rf "$APP/Contents/Resources/python/include" "$APP/Contents/Resources/python/share"

# 4. avvio e Info.plist
cat > "$APP/Contents/MacOS/$NOME" <<SH
#!/bin/bash
R="\$(cd "\$(dirname "\$0")/../Resources" && pwd)"
export PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1
cd "\$R/app"
exec "\$R/python/bin/python3" -m omissis.macapp >>"\$HOME/Library/Logs/$NOME.log" 2>&1
SH
chmod +x "$APP/Contents/MacOS/$NOME"
sed -e "s/__VERSION__/$VERSION/g" -e "s/__NOME__/$NOME/g" -e "s/__BUNDLE_ID__/$BUNDLE_ID/g" "$ROOT/mac/Info.plist" > "$APP/Contents/Info.plist"

# 5. firma ad hoc (necessaria su Apple Silicon; non sostituisce la firma Apple Developer)
codesign --force --deep --sign - "$APP"

# 6. dmg con collegamento ad Applicazioni
STAGE="$OUT/dmg"; mkdir -p "$STAGE"; cp -R "$APP" "$STAGE/"; ln -s /Applications "$STAGE/Applicazioni"
hdiutil create -volname "$NOME" -srcfolder "$STAGE" -ov -format UDZO "$OUT/$NOME-$VERSION.dmg"
rm -rf "$STAGE"
echo "NOME=$NOME" > "$OUT/build.env"
du -sh "$APP" "$OUT/$NOME-$VERSION.dmg"
