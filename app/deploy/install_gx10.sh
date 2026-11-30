#!/usr/bin/env bash
# Installazione di Omissis su ASUS GX10 / DGX Spark (Ubuntu aarch64, GPU GB10).
# Uso:  ./deploy/install_gx10.sh      (dalla cartella omissis-app; chiede sudo solo per il servizio systemd)
set -e
APP="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${OMISSIS_PORT:-8766}"
cd "$APP"
echo "== Omissis in $APP (porta $PORT, utente $USER)"

# 1) ambiente Python isolato
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv || { echo "Manca python3-venv: sudo apt install python3-venv"; exit 1; }
fi
.venv/bin/pip install --upgrade pip -q
if ! .venv/bin/python -c "import torch" 2>/dev/null; then
  echo "== Installo torch con CUDA 13 (aarch64)"
  .venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cu130 \
    || .venv/bin/pip install torch
fi
.venv/bin/pip install -q "gliner==0.2.30" "transformers==5.22.2" pyyaml "accelerate>=1.1.0" pypdf cryptography

# 2) modelli: accetta ../srh-models.tar.gz o ./srh-models.tar.gz
for t in "$APP/srh-models.tar.gz" "$APP/../srh-models.tar.gz"; do
  if [ -f "$t" ] && [ ! -d models/srh-v0.3/final ]; then
    echo "== Estraggo i modelli da $t"; mkdir -p models; tar xzf "$t" -C models
  fi
done
for m in models/srh-v0.2/final models/srh-v0.3/final; do
  [ -d "$m" ] || { echo "Manca $APP/$m : copia srh-models.tar.gz nella cartella e rilancia"; exit 1; }
done

# 3) GPU disponibile?
DEV=$(.venv/bin/python -c "import torch;print('cuda' if torch.cuda.is_available() else 'cpu')")
echo "== Dispositivo: $DEV"

# 4) file di configurazione (Qwen opzionale)
if [ ! -f omissis.env ]; then
  cat > omissis.env <<ENV
# Configurazione Omissis. Dopo una modifica: sudo systemctl restart omissis
OMISSIS_PORT=$PORT
OMISSIS_DEVICE=$DEV
OMISSIS_THRESHOLD=0.4
# Per attivare Qwen (livello Plus) togli il commento e metti URL e nome del modello del vLLM locale:
# q27 di srh-llm (porta 28002):
#OMISSIS_QWEN_URL=http://127.0.0.1:28002/v1
#OMISSIS_QWEN_MODEL=qwen3.8-27b
ENV
fi

# 5) primo caricamento (scarica una volta configurazione e tokenizer del modello base)
echo "== Verifica caricamento modelli"
.venv/bin/python - <<PY
from gliner import GLiNER
for m in ("models/srh-v0.2/final","models/srh-v0.3/final"):
    GLiNER.from_pretrained(m); print("ok", m)
PY

# 6) servizio systemd: parte all'avvio e si riavvia se cade
sudo tee /etc/systemd/system/omissis.service >/dev/null <<UNIT
[Unit]
Description=Omissis - sanitizzazione documenti (solo 127.0.0.1)
After=network-online.target

[Service]
User=$USER
WorkingDirectory=$APP
EnvironmentFile=$APP/omissis.env
ExecStart=$APP/deploy/run_service.sh
Restart=on-failure
RestartSec=5
# se la memoria finisce, meglio fermare Omissis che un modello vLLM
OOMScoreAdjust=500
MemoryMax=8G

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now omissis
sleep 3
systemctl --no-pager --lines=5 status omissis || true
echo
echo "Fatto. Il servizio ascolta solo su 127.0.0.1:$PORT."
echo "Dal Mac apri l'interfaccia con: ./deploy/apri_omissis.sh"
