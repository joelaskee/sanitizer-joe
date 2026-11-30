#!/usr/bin/env bash
# Avvio Omissis sulla Spark. Adatta VENV e MODELLI se servono.
cd "$(dirname "$0")"
VENV="${VENV:-$HOME/ai/Sanitization/.venv}"
MODELLI="${MODELLI:-$HOME/ai/Sanitization/srh/runs/srh-v0.2/final+$HOME/ai/Sanitization/srh/runs/srh-v0.3/final}"
EXTRA=()
[ -n "$QWEN" ] && EXTRA+=(--semantic-url http://localhost:28002/v1 --semantic-model Qwen/Qwen3.8-27B-FP8)
exec "$VENV/bin/python" -m omissis --srh "$MODELLI" --tax tassonomia_studi_professionali_v0.1.yaml \
  --threshold 0.4 --device cuda --no-browser "${EXTRA[@]}" "$@"
