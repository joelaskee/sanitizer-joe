#!/usr/bin/env bash
# Dal Mac: apre il tunnel SSH verso il GX10 (se non c'e' gia') e l'interfaccia nel browser.
# Variabili: OMISSIS_HOST (default 192.168.240.1), OMISSIS_USER (default: utente del Mac), OMISSIS_PORT (default 8766)
HOST="${OMISSIS_HOST:-192.168.240.1}"
RUSER="${OMISSIS_USER:-$USER}"
PORT="${OMISSIS_PORT:-8766}"
URL="http://127.0.0.1:$PORT/"
if [ "$1" = "chiudi" ]; then
  pkill -f "ssh .*-L $PORT:127.0.0.1:$PORT" && echo "Tunnel chiuso." || echo "Nessun tunnel aperto."
  exit 0
fi
if ! curl -s -m 2 "$URL/api/stato" >/dev/null; then
  echo "Apro il tunnel verso $RUSER@$HOST ..."
  ssh -fN -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L "$PORT:127.0.0.1:$PORT" "$RUSER@$HOST" \
    || { echo "Tunnel non riuscito (porta $PORT occupata o host non raggiungibile)."; exit 1; }
  for i in 1 2 3 4 5 6 7 8 9 10; do curl -s -m 2 "$URL/api/stato" >/dev/null && break; sleep 1; done
fi
curl -s -m 2 "$URL/api/stato" || { echo "Il servizio sul GX10 non risponde: ssh $RUSER@$HOST 'journalctl -u omissis -n 50'"; exit 1; }
echo
open "$URL" 2>/dev/null || xdg-open "$URL"
