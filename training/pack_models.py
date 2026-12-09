#!/usr/bin/env python3
"""Prepara i modelli SRH per il download dall'app (da lanciare sulla Spark, nel venv di addestramento).

1. converte i modelli in fp16 (pesi dimezzati; l'app su Mac calcola comunque in fp32)
2. aggiunge configurazione e tokenizer del modello di base (mdeberta) per funzionare offline
3. verifica che tutto si carichi SENZA rete
4. crea gli archivi da caricare nel rilascio GitHub e il manifest models.json per l'app

Uso:
  python pack_models.py --models runs/srh-v0.2/final runs/srh-v0.3/final --out pack --repo joelaskee/omissis-models --tag v1
Poi:  python srh_train.py eval --models pack/stage/models/srh-v0.2/final+pack/stage/models/srh-v0.3/final
      (deve dare circa la stessa copertura dell'unione originale: 94,4% a 0.5, 95,7% a 0.4)
"""
import argparse, hashlib, json, os, shutil, subprocess, sys, tarfile
from pathlib import Path

BASE = "microsoft/mdeberta-v3-base"


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="+", required=True)
    ap.add_argument("--out", default="pack")
    ap.add_argument("--repo", required=True, help="owner/repo del repository privato dei modelli")
    ap.add_argument("--tag", default="v1")
    ap.add_argument("--fp32", action="store_true", help="non convertire in fp16 (download doppio, nessuna approssimazione)")
    a = ap.parse_args()

    from gliner import GLiNER
    from huggingface_hub import snapshot_download
    out = Path(a.out); stage = out / "stage"
    shutil.rmtree(out, ignore_errors=True); stage.mkdir(parents=True)

    names = []
    for m in a.models:
        name = Path(m).parent.name if Path(m).name == "final" else Path(m).name     # runs/srh-v0.2/final -> srh-v0.2
        dst = stage / "models" / name / "final"
        print(f"== {m} -> {dst} ({'fp32' if a.fp32 else 'fp16'})")
        g = GLiNER.from_pretrained(m)
        if not a.fp32:
            g = g.half()
        g.save_pretrained(dst)
        names.append(name)

    print(f"== configurazione e tokenizer di {BASE}")
    snapshot_download(BASE, cache_dir=stage / "hf-cache",
                      allow_patterns=["*.json", "*.model", "*.txt"], ignore_patterns=["*.bin", "*.safetensors", "*.h5", "*.msgpack"])

    print("== verifica di caricamento SENZA rete")
    env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_CACHE=str(stage / "hf-cache"))
    code = ("from gliner import GLiNER;import sys\n"
            "for p in sys.argv[1:]:\n"
            "  g=GLiNER.from_pretrained(p).float()\n"
            "  r=g.predict_entities('Il sig. Mario Rossi, nato a Lucca, ha la tessera FIOM.',['persona','luogo di nascita','sindacato'],threshold=0.3)\n"
            "  print(p, [(e['text'],e['label']) for e in r])\n")
    subprocess.run([sys.executable, "-c", code] + [str(stage / "models" / n / "final") for n in names], env=env, check=True)

    print("== archivi")
    assets = []
    parts = [(f"{n}.tar", [Path("models") / n]) for n in names] + [("hf-base.tar", [Path("hf-cache")])]
    for fname, paths in parts:
        p = out / fname
        with tarfile.open(p, "w") as t:
            for rel in paths:
                t.add(stage / rel, arcname=str(rel))
        assets.append({"name": fname, "size": p.stat().st_size, "sha256": sha256(p)})
        print(f"   {fname}: {p.stat().st_size / 1e6:.0f} MB")

    manifest = {"version": f"{a.tag}", "repo": a.repo, "tag": a.tag,
                "models": [f"models/{n}/final" for n in names], "hf_cache": "hf-cache", "assets": assets}
    (out / "models.json").write_text(json.dumps(manifest, indent=1))
    print(f"\nFatto. Carica nel rilascio '{a.tag}' di {a.repo} i file: " + ", ".join(x["name"] for x in assets))
    print(f"Il manifest per l'app e' {out / 'models.json'}")


if __name__ == "__main__":
    main()
