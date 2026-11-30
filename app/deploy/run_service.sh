#!/usr/bin/env bash
# Avviato da systemd (legge omissis.env).
cd "$(dirname "$0")/.."
ARGS=(--srh "$PWD/models/srh-v0.2/final+$PWD/models/srh-v0.3/final" --tax tassonomia_studi_professionali_v0.1.yaml
      --threshold "${OMISSIS_THRESHOLD:-0.4}" --device "${OMISSIS_DEVICE:-cpu}" --port "${OMISSIS_PORT:-8766}" --no-browser)
exec .venv/bin/python -m omissis "${ARGS[@]}"
