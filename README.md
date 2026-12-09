# Omissis · sanitizzazione privata e sovrana (SRH)

Omissis toglie i dati sensibili da un documento prima di darlo a un'AI, e li rimette al loro posto nella risposta.
Gira interamente su infrastruttura SRH: modelli, documenti e mappe dei segnaposto non escono dalla macchina.

```
documento ──► estrazione ──► regex con checksum ──► modelli SRH (GLiNER) ──► Qwen (opzionale)
          ──► pulizia, coreferenza persone, propagazione valori ──► segnaposto [PERSONA_1], [CF_1], [SALUTE_1]…
          ──► testo per l'AI            risposta dell'AI ──► ripristino ──► testo con i dati veri
```

## Struttura

| Cartella | Contenuto |
|---|---|
| `app/` | applicazione: cascata di sanitizzazione (`omissis/core.py`), estrattori, servizio web, script di installazione |
| `app/deploy/` | installazione su GX10 / DGX Spark (Ubuntu aarch64): servizio systemd, percorso Nginx, integrazione `srh-llm` |
| `training/` | tassonomia, generazione dei dati sintetici e addestramento dei modelli SRH |

I **pesi dei modelli non sono nel repository** (circa 1,1 GB ciascuno) e vanno messi in `app/models/srh-v0.2/final`
e `app/models/srh-v0.3/final` (archivio `srh-models.tar.gz`). Al primo avvio la libreria scarica una volta da
Hugging Face configurazione e tokenizer del modello linguistico di base.

## Installazione

**GX10 / DGX Spark (Ubuntu 24.04, aarch64, GPU GB10)**
```
cd app
cp /percorso/srh-models.tar.gz .
./deploy/install_gx10.sh            # venv, librerie, modelli, servizio systemd "omissis" su 127.0.0.1:8766
./deploy/nginx_omissis_location.sh  # percorso /omissis/ nel server Nginx esistente
bash deploy/patch_srh_llm.sh        # (opzionale) omissis nel comando srh-llm
```
Configurazione in `app/omissis.env` (dispositivo, soglia, Qwen). Log: `journalctl -u omissis -f`.

**Mac (Apple Silicon)**
```
cd app
./install_mac.sh
mkdir -p models && tar xzf /percorso/srh-models.tar.gz -C models
./run_mac.sh                        # DEVICE=mps ./run_mac.sh per la GPU del Mac
```

**Riga di comando** (senza interfaccia): `python -m omissis.core demo` oppure `sanitize --file ... --vault ...` / `restore`.

## Come funziona il servizio web
- Nessun utente e nessuna memoria su disco: ogni lavoro ha un codice casuale e resta in RAM per
  `OMISSIS_TTL_HOURS` (default 8) dall'ultimo uso.
- Per riprendere più tardi o da un altro computer si scarica lo **schema** dei segnaposto, cifrato con una password
  (scrypt + AES-256-GCM), e lo si ricarica al ripristino.
- I log contengono solo eventi tecnici, mai contenuti.
- L'accesso è regolato dalla rete (VPN / Cloudflare), come per gli endpoint dei modelli: il servizio non ha login.

## Modelli SRH
Base `urchade/gliner_multi-v2.1` (Apache 2.0), addestrati sulla tassonomia `training/tassonomia_studi_professionali_v0.1.yaml`
(36 categorie per commercialisti e consulenti del lavoro, profili fiscale e payroll). In produzione si usa l'unione
di `srh-v0.2` e `srh-v0.3` con soglia 0.4: dettagli e comandi in [`training/README.md`](training/README.md).

## Limiti noti
- Le misure di qualità sono su dati sintetici: serve un gold set su documenti reali.
- Categorie di contesto (penale, contenzioso, debiti, riservato aziendale) ancora deboli senza Qwen.
- L'output è testo semplice: l'impaginazione dell'originale si perde.
- Licenza del repository da definire (il modello di base è Apache 2.0).

## App per Mac (Omissis.dmg)
Costruita da GitHub Actions su un Mac Apple Silicon (`.github/workflows/mac-app.yml`, script `mac/build_mac.sh`):
Python autonomo dentro l'app, icona nella barra dei menu, pagina nel browser su 127.0.0.1. I modelli SRH si scaricano al
primo avvio dal rilascio privato `omissis-models` (token in sola lettura dal segreto `OMISSIS_MODELS_TOKEN`) e restano in
`~/Library/Application Support/Omissis/models`. Avvio: Actions → "App Mac" → Run workflow, oppure un tag `app-v1.0.0`.
Log dell'app: `~/Library/Logs/Omissis.log`. L'app ha una firma ad hoc: senza firma Apple Developer, al primo avvio
macOS chiede conferma (Impostazioni di Sistema → Privacy e sicurezza → Apri comunque).

## Cosa anonimizzare (scheda di configurazione)
Nella pagina, "Cosa anonimizzare" → Modifica: 38 categorie in 13 gruppi, tutte attive di default tranne "Tutte le date".
Le scelte e due elenchi di eccezioni ("non anonimizzare mai", "anonimizza sempre") restano nel browser dell'utente e si
possono esportare/importare come file. I modelli riconoscono sempre tutto: la scelta si applica dopo la fusione degli span,
e se uno stesso testo ha piu' etichette basta che una sia attiva perche' venga mascherato. Togliere i dati art. 9 / art. 10
chiede conferma. I risultati mostrano anche cio' che e' stato riconosciuto ma lasciato in chiaro per scelta.

## Marchi (white label)
`brands/<nome>/brand.json` (nome dell'app, bundle id, titolo, colore della fascia, logo o sigla, sigla nella barra dei menu)
più `icon.png` (1024×1024). Costruzione: Actions → "App Mac" → Run workflow con `brand` = `srh` o `giachetti`
(`gh workflow run "App Mac (Omissis.dmg)" -f version=1.0.0 -f brand=giachetti`). L'app compare nel Dock; un clic
sull'icona con l'app gia' aperta riapre la pagina; si chiude dal Dock (Esci) o dalla sigla nella barra dei menu.
