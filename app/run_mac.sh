#!/usr/bin/env bash
# Avvio Omissis su Mac. DEVICE=mps per provare la GPU del Mac (default: cpu, piu' sicuro).
cd "$(dirname "$0")"
D="$(pwd)"
MODELLI="$D/models/srh-v0.2/final+$D/models/srh-v0.3/final"
for m in "$D/models/srh-v0.2/final" "$D/models/srh-v0.3/final"; do
  [ -d "$m" ] || { echo "Manca il modello: $m"; exit 1; }
done
echo "Apro http://127.0.0.1:8765/ (premi Ctrl+C per uscire)"
exec .venv/bin/python -m omissis --srh "$MODELLI" --tax tassonomia_studi_professionali_v0.1.yaml \
  --threshold 0.4 --device "${DEVICE:-cpu}" "$@"
