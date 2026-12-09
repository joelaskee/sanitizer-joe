"""Omissis - servizio web senza utenti e senza memoria persistente.

- Nessun login: l'accesso e' regolato dalla rete (VPN), come per gli endpoint dei modelli.
- Ogni lavoro ha una sessione con codice casuale (128 bit), tenuta SOLO in RAM per OMISSIS_TTL_HOURS (default 8).
- Niente su disco: i file caricati vengono estratti in una cartella temporanea e cancellati subito.
- Per riprendere dopo la scadenza, o da un altro computer, l'utente scarica lo schema segnaposto->dati cifrato
  con una sua password e lo ricarica al momento del ripristino.
- I log contengono solo eventi tecnici, mai contenuti.
"""
import argparse, json, os, secrets, sys, tempfile, threading, time, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

from . import brand, categorie, core, schema
from .extract import ExtractError, extract

TTL = float(os.environ.get("OMISSIS_TTL_HOURS", "8")) * 3600
MAX_SESSIONS = int(os.environ.get("OMISSIS_MAX_SESSIONS", "5000"))
MAX_BYTES = 60 * 1024 * 1024
BRAND = brand.load()
STATE = {"srh": None, "sem": None, "status": "avvio", "cfg": {}}
SESS = {}                      # sid -> {"vault": Vault, "ts": ultimo uso, "lock": Lock}
SESS_LOCK = threading.Lock()


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, file=sys.stderr, flush=True)


# ------------------------------------------------------------- sessioni in RAM
def purge():
    now = time.time()
    with SESS_LOCK:
        old = [k for k, v in SESS.items() if now - v["ts"] > TTL]
        for k in old:
            del SESS[k]
    if old:
        log(f"pulizia: {len(old)} sessioni scadute eliminate, {len(SESS)} attive")


def purger():
    while True:
        time.sleep(300)
        purge()


def new_session(vault=None):
    sid = secrets.token_urlsafe(16)
    with SESS_LOCK:
        if len(SESS) >= MAX_SESSIONS:                       # elimina le piu' vecchie
            for k, _ in sorted(SESS.items(), key=lambda kv: kv[1]["ts"])[:len(SESS) - MAX_SESSIONS + 1]:
                del SESS[k]
        SESS[sid] = {"vault": vault or core.Vault(), "ts": time.time(), "lock": threading.Lock()}
    return sid


def get_session(sid):
    if not sid:
        return None
    with SESS_LOCK:
        s = SESS.get(sid)
        if s and time.time() - s["ts"] > TTL:
            del SESS[sid]
            s = None
        if s:
            s["ts"] = time.time()
        return s


def expires(sid):
    s = SESS.get(sid)
    return int(s["ts"] + TTL) if s else None


# ------------------------------------------------------------- modelli
def default_models_dir():
    mac = Path.home() / "Library" / "Application Support"
    return (mac / "Omissis" / "models") if mac.exists() else (Path.home() / ".omissis" / "models")


def fetch_models(cfg):
    """Modelli non indicati ma manifest presente (app per Mac): scarica al primo avvio, poi usa la copia locale."""
    from . import models_dl
    mpath = Path(cfg["manifest"])
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    tok = os.environ.get("OMISSIS_MODELS_TOKEN", "")
    tfile = mpath.with_name("models_token")
    if not tok and tfile.exists():
        tok = tfile.read_text().strip()
    dest = Path(os.environ.get("OMISSIS_MODELS_DIR", default_models_dir()))
    local = os.environ.get("OMISSIS_MODELS_LOCAL") or str(Path.home() / "Downloads" / "omissis-modelli")

    def say(t):
        STATE["status"] = t
    models_dl.ensure_models(dest, manifest, tok, say, local if Path(local).is_dir() else None)
    os.environ["HF_HUB_CACHE"] = str(dest / manifest.get("hf_cache", "hf-cache"))
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    cfg["srh"] = "+".join(str(dest / m) for m in manifest["models"])


def load_models(cfg):
    try:
        if cfg.get("manifest") and not cfg.get("srh_paths_given"):
            fetch_models(cfg)
        if cfg.get("srh"):
            STATE["status"] = "carico i modelli SRH"
            STATE["srh"] = core.srh_detector(cfg["srh"].split("+"), cfg["tax"], cfg["threshold"], cfg["profile"], cfg["device"])
        if cfg.get("semantic_url"):
            STATE["sem"] = core.llm_semantic(cfg["semantic_url"], cfg["semantic_model"])
        STATE["status"] = "pronto"
    except Exception as e:
        STATE["status"] = f"errore nel caricamento dei modelli: {e}"


def read_config(header):
    """Configurazione inviata dalla pagina (salvata nel browser dell'utente): categorie attive ed eccezioni."""
    if not header:
        return {}
    try:
        c = json.loads(unquote(header))
    except ValueError:
        raise ValueError("Configurazione non valida: ripristina le impostazioni predefinite.")
    note = set(categorie.tutte())
    out = {}
    if isinstance(c.get("selezionate"), list):
        out["selezionate"] = [x for x in c["selezionate"] if x in note]
    for k in ("mai", "sempre"):
        if isinstance(c.get(k), list):
            out[k] = [str(x)[:200] for x in c[k][:500] if str(x).strip()]
    return out


def text_from_request(handler, raw):
    fname = handler.headers.get("X-Filename")
    if not fname:
        return raw.decode("utf-8")
    fname = unquote(fname)
    with tempfile.TemporaryDirectory() as d:          # cancellata all'uscita
        tmp = Path(d) / ("file" + Path(fname).suffix.lower())
        tmp.write_bytes(raw)
        return extract(tmp, fname)


class H(BaseHTTPRequestHandler):
    token = ""
    port = 0

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json", extra=None):
        b = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if "text" in ctype or "json" in ctype else ""))
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def _host_ok(self):
        return self.headers.get("Host", "") in (f"127.0.0.1:{self.port}", f"localhost:{self.port}")

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"errore": "host non ammesso"})
        if self.path == "/":
            page = (Path(__file__).parent / "ui.html").read_text(encoding="utf-8")
            page = brand.render(page, BRAND).replace("__TOKEN__", self.token).replace("__TTL_H__", str(round(TTL / 3600, 1)).rstrip("0").rstrip("."))
            return self._send(200, page.encode(), "text/html",
                              {"Content-Security-Policy": "default-src 'self'; img-src 'self' data:; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'",
                               "X-Frame-Options": "DENY"})
        if self.path == "/api/categorie":
            return self._send(200, categorie.catalogo(STATE["cfg"].get("tax", "")))
        if self.path == "/api/stato":
            return self._send(200, {"stato": STATE["status"], "srh": bool(STATE["srh"]), "qwen": bool(STATE["sem"]),
                                    "sessioni": len(SESS), "ttl_ore": TTL / 3600})
        self._send(404, {"errore": "non trovato"})

    def do_POST(self):
        if not self._host_ok() or self.headers.get("X-Token") != self.token:
            return self._send(403, {"errore": "non autorizzato"})
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BYTES:
            return self._send(413, {"errore": "file troppo grande (max 60 MB)"})
        raw = self.rfile.read(n)
        try:
            if self.path == "/api/sanitizza":
                return self.sanitizza(raw)
            if self.path == "/api/ripristina":
                return self.ripristina(raw)
            if self.path == "/api/schema/scarica":
                return self.schema_scarica(raw)
            if self.path == "/api/schema/carica":
                return self.schema_carica(raw)
            if self.path == "/api/sessione/chiudi":
                sid = json.loads(raw or b"{}").get("sessione")
                with SESS_LOCK:
                    SESS.pop(sid, None)
                return self._send(200, {"ok": True})
        except (ExtractError, ValueError) as e:
            return self._send(400, {"errore": str(e)})
        except Exception as e:
            log(f"errore interno: {type(e).__name__}")
            return self._send(500, {"errore": f"{type(e).__name__}: {e}"})
        self._send(404, {"errore": "non trovato"})

    # --- 1. sanitizzazione: crea o continua la sessione
    def sanitizza(self, raw):
        if STATE["cfg"].get("srh") and STATE["srh"] is None:
            # mai sanitizzare con le sole regex se i modelli sono previsti ma non ancora pronti (o in errore)
            raise ValueError(f"Modelli di riconoscimento non pronti ({STATE['status']}): nessun documento elaborato. Riprova tra qualche secondo.")
        text = text_from_request(self, raw)
        if not text.strip():
            raise ValueError("Nessun testo trovato nel documento.")
        sid = self.headers.get("X-Sessione") or ""
        s = get_session(sid)
        if not s:
            sid = new_session()
            s = get_session(sid)
        use_sem = self.headers.get("X-Qwen", "1") != "0"
        cfg = read_config(self.headers.get("X-Config"))
        sel = cfg.get("selezionate")
        art = {c for g in categorie.GRUPPI if g[0] in categorie.SENSIBILI for c in g[2]}
        if sel is not None and not (set(sel) & art):
            use_sem = False                       # niente art. 9/10 da cercare: Qwen non serve
        with s["lock"]:
            out, spans, leaks, chiaro = core.sanitize(text, s["vault"], None, STATE["sem"] if use_sem else None,
                                                      frozenset({"IMPORTO"}), STATE["srh"], False, cfg, True)
        log(f"sanitizzazione: {len(text)} caratteri, {len(spans)} elementi, {len(chiaro)} lasciati in chiaro per scelta")
        ents = [{"label": x.label, "fonte": x.source, "score": round(x.score, 2), "testo": text[x.start:x.end]} for x in spans]
        nome = lambda x: categorie.NOMI.get(next(iter(sorted(x.cats))), x.label) if x.cats else x.label
        chiaro_out = [{"label": nome(x), "testo": text[x.start:x.end]} for x in chiaro]
        return self._send(200, {"sessione": sid, "scade": expires(sid), "testo": out, "entita": ents, "fughe": leaks,
                                "in_chiaro": chiaro_out,
                                "livelli": {"srh": STATE["srh"] is not None, "qwen": bool(use_sem and STATE["sem"])}})

    # --- 2. ripristino: serve una sessione valida (eventualmente ricreata da uno schema)
    def ripristina(self, raw):
        sid = self.headers.get("X-Sessione") or ""
        s = get_session(sid)
        if not s:
            raise ValueError("Sessione scaduta o assente: carica lo schema (.omissis) con la sua password.")
        text = text_from_request(self, raw)
        with s["lock"]:
            res, orphans = core.restore(text, s["vault"])
        log(f"ripristino: {len(text)} caratteri, {len(orphans)} segnaposto non trovati")
        return self._send(200, {"testo": res, "orfani": orphans, "scade": expires(sid)})

    def schema_scarica(self, raw):
        d = json.loads(raw)
        s = get_session(d.get("sessione"))
        if not s:
            raise ValueError("Sessione scaduta: lo schema non è più disponibile sul server.")
        with s["lock"]:
            blob = schema.encrypt(s["vault"].to_dict(), d.get("password", ""))
        return self._send(200, blob, "application/octet-stream",
                          {"Content-Disposition": 'attachment; filename="schema.omissis"'})

    def schema_carica(self, raw):
        pw = unquote(self.headers.get("X-Password", ""))
        vault = core.Vault.from_dict(schema.decrypt(raw, pw))
        sid = new_session(vault)
        log(f"schema caricato: {len(vault.rev)} segnaposto")
        return self._send(200, {"sessione": sid, "scade": expires(sid), "segnaposto": len(vault.rev)})


def main(argv=None):
    ap = argparse.ArgumentParser(prog="omissis", description="Servizio web di sanitizzazione e ripristino (senza utenti, senza memoria persistente).")
    ap.add_argument("--srh", default=os.environ.get("OMISSIS_SRH", ""), help="modelli GLiNER SRH, separati da '+'")
    ap.add_argument("--tax", default=os.environ.get("OMISSIS_TAX", "tassonomia_studi_professionali_v0.1.yaml"))
    ap.add_argument("--threshold", type=float, default=0.4)
    ap.add_argument("--profile", default="fiscale", choices=["fiscale", "payroll"])
    ap.add_argument("--device", default="auto", help="auto | cpu | cuda | mps")
    ap.add_argument("--semantic-url", default=os.environ.get("OMISSIS_QWEN_URL", ""))
    ap.add_argument("--semantic-model", default=os.environ.get("OMISSIS_QWEN_MODEL", ""))
    ap.add_argument("--models-manifest", default=os.environ.get("OMISSIS_MODELS_MANIFEST", ""),
                    help="models.json: scarica i modelli SRH al primo avvio se --srh non e' indicato")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args(argv)

    STATE["cfg"] = {"srh": a.srh, "tax": a.tax, "threshold": a.threshold, "profile": a.profile, "device": a.device,
                    "semantic_url": a.semantic_url, "semantic_model": a.semantic_model,
                    "manifest": a.models_manifest, "srh_paths_given": bool(a.srh)}
    if a.models_manifest and not a.srh:
        STATE["cfg"]["srh"] = "(da scaricare)"      # finche' i modelli non ci sono, niente sanitizzazione con le sole regole
    # chiave della pagina stabile tra i riavvii (le schede aperte continuano a funzionare)
    tok_file = Path(os.environ.get("OMISSIS_TOKEN_FILE", Path.home() / ".omissis" / "token"))
    try:
        tok = tok_file.read_text().strip()
    except OSError:
        tok = ""
    if len(tok) < 20:
        tok = secrets.token_urlsafe(24)
        try:
            tok_file.parent.mkdir(parents=True, exist_ok=True)
            tok_file.write_text(tok)
            os.chmod(tok_file, 0o600)
        except OSError:
            pass
    H.token, H.port = tok, a.port
    try:
        categorie.controlla(a.tax)
    except Exception as e:
        log(f"attenzione: {e}")
    threading.Thread(target=load_models, args=(STATE["cfg"],), daemon=True).start()
    threading.Thread(target=purger, daemon=True).start()
    if not a.srh and not a.models_manifest:
        STATE["status"] = "pronto (solo regex: nessun modello SRH indicato)"
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)
    url = f"http://127.0.0.1:{a.port}/"
    log(f"Omissis in ascolto su {url} (sessioni in RAM, scadenza {TTL / 3600:g} ore)")
    if not a.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
