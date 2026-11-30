#!/usr/bin/env bash
# Installazione di Omissis su Mac (Apple Silicon). Crea un ambiente isolato in ./.venv
set -e
cd "$(dirname "$0")"
PY=""
for c in python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)'; then PY="$c"; break; fi
done
[ -z "$PY" ] && { echo "Serve Python 3.10 o piu' recente (es. brew install python@3.12)"; exit 1; }
echo "Uso $($PY -V) ($(command -v $PY))"
$PY -m venv .venv
. .venv/bin/activate
pip install --upgrade pip
pip install torch "gliner==0.2.30" "transformers==5.22.2" pyyaml pypdf cryptography
python - <<'PYEOF'
import torch, gliner
print("torch", torch.__version__, "| MPS disponibile:", torch.backends.mps.is_available())
PYEOF
echo
echo "Fatto. Metti i modelli in ./models/srh-v0.2/final e ./models/srh-v0.3/final, poi lancia ./run_mac.sh"
