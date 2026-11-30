# Omissis (app locale, versione Ubuntu / DGX Spark)

App web che gira solo su questo computer (127.0.0.1): sanitizza documenti e ripristina le risposte dell'AI.

## Avvio
    tar xzf omissis-app.tar.gz && cd omissis-app
    ./run.sh                      # regex + modelli SRH
    QWEN=1 ./run.sh               # aggiunge Qwen (vLLM su :28002)
Poi apri http://127.0.0.1:8765/ . Dal tuo Mac, con tunnel: `ssh -L 8765:127.0.0.1:8765 dgxadmin@spark-bf4c`.

## Dipendenze
Solo libreria standard + ambiente SRH esistente. Estrazione file: pdftotext e libreoffice già presenti;
per le scansioni: `sudo apt install tesseract-ocr tesseract-ocr-ita`.

## Dove stanno i dati
Vault per pratica in `~/.omissis/vaults/<pratica>.json` (permessi 600, ancora in chiaro: cifratura in arrivo).

## Formati
.pdf .docx .xlsx .doc .xls .rtf .odt .eml .txt .csv + immagini (con OCR). Il risultato è testo semplice.

## Mac (Apple Silicon)
    ./install_mac.sh      # una volta sola
    # copia i modelli in models/srh-v0.2/final e models/srh-v0.3/final
    ./run_mac.sh          # DEVICE=mps ./run_mac.sh per provare la GPU
Sul Mac non c'e' Qwen: livello Base (regex + SRH). Per i PDF usa pypdf; OCR e .doc/.xls non disponibili senza tesseract/LibreOffice.

## GX10 in datacenter (servizio sempre attivo)
Sul GX10, una volta:  ./deploy/install_gx10.sh   (venv, modelli, servizio systemd "omissis" su 127.0.0.1:8766)
Dal Mac:              ./deploy/apri_omissis.sh   (tunnel SSH + browser);  ./deploy/apri_omissis.sh chiudi
Log:                  journalctl -u omissis -f      Riavvio: sudo systemctl restart omissis
Qwen (Plus):          impostare OMISSIS_QWEN_URL / OMISSIS_QWEN_MODEL in omissis.env, poi restart.

## Servizio in VPN, senza utenti e senza memoria persistente
Sul GX10:  ./deploy/nginx_omissis_location.sh   -> https://192.168.240.1/omissis/
Percorso aggiunto al server Nginx gia' autorizzato (nessuna porta nuova); sul dominio pubblico risponde 404.
- Lavori in RAM per OMISSIS_TTL_HOURS (default 8) dall'ultimo uso, poi cancellati; nulla su disco.
- Dopo la scadenza o da un altro computer: schema .omissis cifrato con password (scrypt + AES-GCM).
