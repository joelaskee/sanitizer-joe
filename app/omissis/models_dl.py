"""Scarico dei modelli SRH al primo avvio da un rilascio GitHub (repository privato, token in sola lettura).

Il manifest (models.json, distribuito con l'app) elenca gli archivi del rilascio con impronta SHA-256.
Il download riprende se interrotto, ogni archivio e' verificato prima di essere estratto, e in alternativa
gli archivi si possono importare a mano da un file locale (rete dello studio che blocca GitHub).
"""
import hashlib, json, os, shutil, tarfile, urllib.error, urllib.request
from pathlib import Path

API = os.environ.get("OMISSIS_GH_API", "https://api.github.com")


class ModelError(Exception):
    pass


def _req(url, token, accept="application/vnd.github+json"):
    r = urllib.request.Request(url, headers={"Accept": accept, "X-GitHub-Api-Version": "2022-11-28",
                                             "User-Agent": "omissis-app"})
    if token:
        # non riinviato sul redirect verso lo storage dei file (che rifiuterebbe due autenticazioni)
        r.add_unredirected_header("Authorization", f"Bearer {token}")
    return r


def sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


def installed(dest, manifest):
    mark = Path(dest) / ".installed.json"
    try:
        return json.loads(mark.read_text()).get("version") == manifest["version"]
    except (OSError, ValueError):
        return False


def _asset_ids(manifest, token):
    url = f"{API}/repos/{manifest['repo']}/releases/tags/{manifest['tag']}"
    try:
        with urllib.request.urlopen(_req(url, token), timeout=30) as r:
            rel = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 404):
            raise ModelError("Accesso ai modelli negato: token scaduto o non valido. Serve una versione aggiornata dell'app.")
        raise ModelError(f"GitHub ha risposto con errore {e.code}.")
    except OSError as e:
        raise ModelError(f"Impossibile raggiungere GitHub ({e}). Controlla la connessione o importa i modelli da file.")
    return {a["name"]: a["id"] for a in rel.get("assets", [])}


def _download(asset_id, out, size, manifest, token, progress):
    part = Path(str(out) + ".part")
    have = part.stat().st_size if part.exists() else 0
    if have > size:
        part.unlink(); have = 0
    req = _req(f"{API}/repos/{manifest['repo']}/releases/assets/{asset_id}", token, "application/octet-stream")
    if have:
        req.add_header("Range", f"bytes={have}-")
    with urllib.request.urlopen(req, timeout=60) as r, open(part, "ab" if have and r.status == 206 else "wb") as f:
        if r.status != 206:
            have = 0
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b); have += len(b)
            progress(have)
    part.rename(out)


def _extract(archive, dest):
    """Estrazione sicura: niente percorsi assoluti o con '..', link simbolici solo verso file dentro dest
    (la cache di Hugging Face usa link relativi snapshots -> blobs)."""
    dest = Path(dest).resolve()
    with tarfile.open(archive) as t:
        for m in t.getmembers():
            if m.name.startswith("/") or ".." in Path(m.name).parts or m.islnk() or not (m.isfile() or m.isdir() or m.issym()):
                raise ModelError(f"Archivio non valido: {m.name}")
            if m.issym():
                target = (dest / Path(m.name).parent / m.linkname).resolve()
                if os.path.isabs(m.linkname) or not str(target).startswith(str(dest) + os.sep):
                    raise ModelError(f"Collegamento non valido nell'archivio: {m.name}")
        try:
            t.extractall(dest, filter="data")
        except TypeError:            # Python senza filtri di estrazione
            t.extractall(dest)


def ensure_models(dest, manifest, token="", progress=None, local_dir=None):
    """Scarica (o importa da local_dir) e installa i modelli in dest. progress(testo) per lo stato."""
    dest = Path(dest)
    if installed(dest, manifest):
        return dest
    say = progress or (lambda t: None)
    dest.mkdir(parents=True, exist_ok=True)
    tmp = dest / ".download"
    tmp.mkdir(exist_ok=True)
    total = sum(a["size"] for a in manifest["assets"])
    ids = None
    done = 0
    for a in manifest["assets"]:
        out = tmp / a["name"]
        src = Path(local_dir) / a["name"] if local_dir else None
        if src and src.exists():
            say(f"copio {a['name']}"); shutil.copyfile(src, out)
        elif not (out.exists() and out.stat().st_size == a["size"]):
            ids = ids or _asset_ids(manifest, token)
            if a["name"] not in ids:
                raise ModelError(f"Nel rilascio manca {a['name']}.")
            base = done
            _download(ids[a["name"]], out, a["size"], manifest, token,
                      lambda n: say(f"scarico i modelli {int(100 * (base + n) / total)}%"))
        say(f"verifico {a['name']}")
        if sha256(out) != a["sha256"]:
            out.unlink()
            raise ModelError(f"{a['name']} danneggiato o non autentico (impronta diversa): riprova.")
        done += a["size"]
    say("installo i modelli")
    for a in manifest["assets"]:
        _extract(tmp / a["name"], dest)
    shutil.rmtree(tmp, ignore_errors=True)
    (dest / ".installed.json").write_text(json.dumps({"version": manifest["version"]}))
    return dest
