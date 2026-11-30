#!/usr/bin/env bash
# Aggiunge "omissis" al comando srh-llm (stato, start, stop, restart, logs, smoke) come servizio systemd locale.
# Non tocca endpoints.map ne' Nginx. Fa un backup e lo ripristina se la sintassi non torna.
set -euo pipefail
S="${SRH_LLM:-$HOME/srh-llm/srh-llm}"
[ -f "$S" ] || { echo "Non trovo $S"; exit 1; }
if grep -q "# >>> omissis" "$S"; then echo "Patch gia' presente in $S"; exit 0; fi
BAK="$S.bak-omissis-$(date +%F-%H%M)"
cp -p "$S" "$BAK"
echo "Backup: $BAK"

BLOCK="$(mktemp)"
cat > "$BLOCK" <<'OMX'
# >>> omissis: sanitizzatore SRH, servizio systemd locale (non Docker, non esposto da Nginx)
OMISSIS_PORT="${OMISSIS_PORT:-8766}"
eval "$(declare -f container_name | sed '1s/^container_name/_orig_container_name/')"
eval "$(declare -f port_for      | sed '1s/^port_for/_orig_port_for/')"
eval "$(declare -f state_for     | sed '1s/^state_for/_orig_state_for/')"
eval "$(declare -f health_for    | sed '1s/^health_for/_orig_health_for/')"
eval "$(declare -f stop_one      | sed '1s/^stop_one/_orig_stop_one/')"
eval "$(declare -f start_one     | sed '1s/^start_one/_orig_start_one/')"
eval "$(declare -f show_logs     | sed '1s/^show_logs/_orig_show_logs/')"
eval "$(declare -f smoke         | sed '1s/^smoke/_orig_smoke/')"
eval "$(declare -f endpoint_for  | sed '1s/^endpoint_for/_orig_endpoint_for/')"
eval "$(declare -f usage         | sed '1s/^usage/_orig_usage/')"

_omx_stato() { curl -s --noproxy '*' --max-time 2 "http://127.0.0.1:${OMISSIS_PORT}/api/stato" 2>/dev/null || true; }
container_name() { if [[ "${1:-}" == omissis ]]; then echo "systemd"; else _orig_container_name "$@"; fi; }
port_for()       { if [[ "${1:-}" == omissis ]]; then echo "$OMISSIS_PORT"; else _orig_port_for "$@"; fi; }
state_for() {
  if [[ "${1:-}" != omissis ]]; then _orig_state_for "$@"; return; fi
  if ! systemctl cat omissis >/dev/null 2>&1; then echo "absent"; return 0; fi
  case "$(systemctl is-active omissis 2>/dev/null || true)" in
    active) echo "running" ;; activating) echo "starting" ;; *) echo "stopped" ;;
  esac
}
health_for() {
  if [[ "${1:-}" != omissis ]]; then _orig_health_for "$@"; return; fi
  local j; j="$(_omx_stato)"
  if [[ "$j" == *'"stato": "pronto'* ]]; then echo "ready"; elif [[ -n "$j" ]]; then echo "loading"; else echo "-"; fi
}
endpoint_for() {
  if [[ "${1:-}" == "$OMISSIS_PORT" ]]; then echo "${OMISSIS_URL:-https://ambassador-ai.basedigitale.com/omissis/} (web UI, solo VPN)"
  else _orig_endpoint_for "$@"; fi
}
stop_one() {
  if [[ "${1:-}" != omissis ]]; then _orig_stop_one "$@"; return; fi
  sudo systemctl stop omissis && echo "Stopped omissis"
}
start_one() {
  if [[ "${1:-}" != omissis ]]; then _orig_start_one "$@"; return; fi
  START_HEADROOM_GB="${OMISSIS_HEADROOM_GB:-6}" guard_memory 0 omissis || return 1
  sudo systemctl start omissis
  echo -n "Avvio omissis"
  local i
  for i in $(seq 1 60); do
    if [[ "$(health_for omissis)" == ready ]]; then echo " ... pronto su 127.0.0.1:${OMISSIS_PORT}"; return 0; fi
    [[ "$(state_for omissis)" == stopped ]] && { echo " ... FERMATO (vedi: srh-llm logs omissis)"; return 1; }
    echo -n "."; sleep 2
  done
  echo " ... non ancora pronto dopo 120 s"
}
show_logs() { if [[ "${1:-}" == omissis ]]; then journalctl -u omissis -n 100 -f --no-pager; else _orig_show_logs "$@"; fi; }
smoke() {
  if [[ "${1:-}" != omissis ]]; then _orig_smoke "$@"; return; fi
  _omx_stato; echo
}
usage() { _orig_usage; echo; echo "Omissis (sanitizzatore, systemd, porta ${OMISSIS_PORT}): srh-llm start|stop|restart|logs|smoke omissis"; }
# <<< omissis
OMX

TMP="$(mktemp)"
awk -v blk="$BLOCK" '
  /^cmd="\$\{1:-status\}"/ && !done { while ((getline l < blk) > 0) print l; print ""; done=1 }
  /^  for m in qwenvl huihui flash q27 q36moe inkling emb rerank timestral; do$/ { sub(/timestral; do$/, "timestral omissis; do") }
  { print }
' "$S" > "$TMP"

grep -q "# >>> omissis" "$TMP" || { echo "Punto di inserimento non trovato: nessuna modifica."; rm -f "$TMP" "$BLOCK"; exit 1; }
grep -q "timestral omissis; do" "$TMP" || echo "ATTENZIONE: riga della tabella non trovata, omissis non comparira' in 'status'."
if bash -n "$TMP"; then
  cat "$TMP" > "$S"; rm -f "$TMP" "$BLOCK"
  echo "srh-llm aggiornato."
else
  echo "Errore di sintassi: lascio il file originale."; rm -f "$TMP" "$BLOCK"; exit 1
fi

# Il servizio deve ripartire anche dopo un TERM (es. earlyoom)
if [ -f /etc/systemd/system/omissis.service ] && grep -q '^Restart=on-failure' /etc/systemd/system/omissis.service; then
  sudo sed -i 's/^Restart=on-failure/Restart=always/' /etc/systemd/system/omissis.service
  sudo systemctl daemon-reload
  echo "Servizio impostato a Restart=always."
fi
"$S" status
