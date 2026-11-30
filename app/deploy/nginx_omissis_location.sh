#!/usr/bin/env bash
# Aggiunge Omissis come percorso /omissis/ nel server Nginx GIA' autorizzato (quello degli endpoint dei modelli).
# Nessuna nuova porta: l'accesso e' regolato a monte (WARP / Cloudflare Access), come per i modelli.
#   ./deploy/nginx_omissis_location.sh            installa
#   ./deploy/nginx_omissis_location.sh rimuovi    toglie tutto e ripristina
set -euo pipefail
PRIV_HOST="${OMISSIS_PRIVATE_HOST:-192.168.240.1}"
BACK_PORT="${OMISSIS_PORT:-8766}"
ANCHOR="${OMISSIS_ANCHOR:-/qwen3-27b/}"        # location esistente prima della quale inserire l'include
SNIP=/etc/nginx/snippets/omissis.conf
# OMISSIS_PRIVATE_ONLY=1: risponde solo se si arriva con l'IP privato (404 sul dominio pubblico).
# Default: stesse regole di accesso degli endpoint dei modelli.
HOSTCHECK=""
[ "${OMISSIS_PRIVATE_ONLY:-0}" = "1" ] && HOSTCHECK="    if (\$host != \"${PRIV_HOST}\") { return 404; }
"
INC="    include snippets/omissis.conf;   # omissis"

# 0) togli il server separato sulla 8443 se c'e' (versione precedente)
if [ -e /etc/nginx/sites-enabled/omissis ] || [ -e /etc/nginx/sites-available/omissis ]; then
  sudo rm -f /etc/nginx/sites-enabled/omissis /etc/nginx/sites-available/omissis
  echo "Rimosso il server Nginx separato sulla 8443."
fi

FILE=$(sudo grep -RlE "location[[:space:]]+${ANCHOR}" /etc/nginx/sites-enabled /etc/nginx/conf.d /etc/nginx/nginx.conf 2>/dev/null | head -1 || true)

if [ "${1:-}" = "rimuovi" ]; then
  [ -n "$FILE" ] && sudo sed -i '/include snippets\/omissis.conf;   # omissis/d' "$(readlink -f "$FILE")"
  sudo rm -f "$SNIP"; sudo nginx -t && sudo systemctl reload nginx; echo "Omissis tolto da Nginx."; exit 0
fi

[ -n "$FILE" ] || { echo "Non trovo 'location $ANCHOR' nella configurazione Nginx. Incollami: sudo nginx -T | grep -n -E 'server_name|listen|location|include'"; exit 1; }
FILE="$(readlink -f "$FILE")"
echo "Configurazione Nginx dei modelli: $FILE"

sudo mkdir -p /etc/nginx/snippets
sudo tee "$SNIP" >/dev/null <<NGX
# Omissis (sanitizzatore SRH). Stesse regole di accesso degli endpoint dei modelli sul dominio.
location = /omissis {
$HOSTCHECK    return 301 /omissis/;
}
location /omissis/ {
$HOSTCHECK    proxy_pass http://127.0.0.1:${BACK_PORT}/;
    proxy_set_header Host 127.0.0.1:${BACK_PORT};
    proxy_set_header Authorization "";
    client_max_body_size 60m;
    proxy_read_timeout 600s;
    proxy_send_timeout 600s;
    proxy_request_buffering off;
    proxy_buffering off;
    access_log off;
}
NGX

if ! sudo grep -q "include snippets/omissis.conf" "$FILE"; then
  BAK="$FILE.bak-omissis-$(date +%F-%H%M)"
  sudo cp -p "$FILE" "$BAK"; echo "Backup: $BAK"
  sudo awk -v inc="$INC" -v a="$ANCHOR" '
    !done && $0 ~ "^[[:space:]]*location[[:space:]]+" a { print inc; done=1 } { print }' "$BAK" | sudo tee "$FILE" >/dev/null
fi

if sudo nginx -t; then
  sudo systemctl reload nginx
  echo
  echo "Pronto: https://${PRIV_HOST}/omissis/"
  echo "Verifica: curl -sk https://${PRIV_HOST}/omissis/api/stato"
else
  echo "Configurazione non valida: ripristino il backup."
  [ -n "${BAK:-}" ] && sudo cp -p "$BAK" "$FILE"
  sudo nginx -t && sudo systemctl reload nginx
  exit 1
fi
