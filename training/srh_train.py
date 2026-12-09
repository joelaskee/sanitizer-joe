#!/usr/bin/env python3
"""
srh_train.py - fine-tuning e valutazione di GLiNER sulla tassonomia SRH.

  prep     converte i JSONL di srh_gen.py nel formato GLiNER (con etichette variabili)
  train    fine-tuning di gliner_multi-v2.1 (o di un tuo checkpoint)
  eval     confronta uno o piu' modelli sull'eval set (per categoria, con soglie)
  predict  applica un modello a un file di testo, con le etichette canoniche

Esempi
  python srh_train.py train --tax tassonomia_studi_professionali_v0.1.yaml --data data --out runs/srh-v0.1
  python srh_train.py eval  --tax ... --data data --models urchade/gliner_multi-v2.1,runs/srh-v0.1/final
  (usa A+B per valutare l'unione delle predizioni di due modelli: --models runs/a/final,runs/a/final+runs/b/final)
  python srh_train.py predict --tax ... --model runs/srh-v0.1/final --file documento.txt
"""
import argparse, json, math, random, sys, time
from collections import defaultdict
from pathlib import Path

import yaml

from srh_gen import words  # stesso splitter di GLiNER


def load_tax(path):
    tax = yaml.safe_load(open(path, encoding="utf-8"))
    cats = tax["categorie"]
    canon = {c["id"]: c["etichette"][0] for c in cats}
    return tax, cats, canon


def to_item(ex, labmap):
    toks = words(ex["text"])
    starts = [t[1] for t in toks]
    ends = [t[2] for t in toks]
    ner, used = [], set()
    for s in ex["spans"]:
        idx = [k for k in range(len(toks)) if ends[k] > s["start"] and starts[k] < s["end"]]
        if not idx:
            continue
        i, j = idx[0], idx[-1]
        if any(k in used for k in range(i, j + 1)):
            continue
        used.update(range(i, j + 1))
        ner.append([i, j, labmap[s["label"]]])
    return {"tokenized_text": [t[0] for t in toks], "ner": ner}


def make_set(rows, cats, canon, rng, copies=1, canonical_p=0.5):
    """Ogni copia usa formulazioni diverse delle etichette (augmentation):
    con probabilita' canonical_p la frase canonica, altrimenti una variante."""
    out = []
    for _ in range(copies):
        for ex in rows:
            labmap = {c["id"]: (canon[c["id"]] if rng.random() < canonical_p else rng.choice(c["etichette"])) for c in cats}
            out.append(to_item(ex, labmap))
    return out


def read_jsonl(p):
    return [json.loads(l) for l in open(p, encoding="utf-8")]


# ----------------------------------------------------------------------
def cmd_prep(a):
    tax, cats, canon = load_tax(a.tax)
    rng = random.Random(a.seed)
    for split, copies in (("train", a.copies), ("eval", 1)):
        rows = read_jsonl(Path(a.data) / f"{split}.jsonl")
        items = make_set(rows, cats, canon, rng, copies, 1.0 if split == "eval" else a.canonical_p)
        json.dump(items, open(Path(a.data) / f"{split}.gliner.json", "w", encoding="utf-8"), ensure_ascii=False)
        n_ent = sum(len(i["ner"]) for i in items)
        print(f"{split}: {len(items)} esempi, {n_ent} entita'")


def cmd_train(a):
    from gliner import GLiNER
    tax, cats, canon = load_tax(a.tax)
    rng = random.Random(a.seed)
    train_rows = read_jsonl(Path(a.data) / "train.jsonl")
    eval_rows = read_jsonl(Path(a.data) / "eval.jsonl")
    train = make_set(train_rows, cats, canon, rng, a.copies, a.canonical_p)
    evalset = make_set(eval_rows, cats, canon, rng, 1, 1.0)
    rng.shuffle(train)
    steps = a.max_steps or math.ceil(len(train) / a.bs) * a.epochs
    print(f"train {len(train)} esempi, eval {len(evalset)}, {steps} step, batch {a.bs}")
    model = GLiNER.from_pretrained(a.base)
    if a.device and a.device != "auto":
        model.to(a.device)
    t0 = time.time()
    model.train_model(
        train, evalset, output_dir=a.out,
        learning_rate=a.lr, others_lr=a.others_lr, weight_decay=0.01, others_weight_decay=0.01,
        lr_scheduler_type="cosine", warmup_ratio=0.1,
        per_device_train_batch_size=a.bs, per_device_eval_batch_size=a.bs,
        max_steps=steps, save_steps=a.save_steps, save_total_limit=2, logging_steps=20,
        bf16=a.bf16, dataloader_num_workers=2, report_to="none",
    )
    final = Path(a.out) / "final"
    model.save_pretrained(final)
    print(f"fatto in {(time.time() - t0) / 60:.1f} min -> {final}")


# ----------------------------------------------------------------------
def predict_doc(model, text, cats, canon, threshold, group_size):
    inv = {v: k for k, v in canon.items()}
    labels = [canon[c["id"]] for c in cats]
    groups = [labels[i:i + group_size] for i in range(0, len(labels), group_size)] if group_size else [labels]
    preds = []
    for g in groups:
        for e in model.predict_entities(text, g, threshold=threshold, flat_ner=True):
            preds.append({"start": e["start"], "end": e["end"], "label": inv[e["label"]], "score": e["score"]})
    return preds


def iou(a, b):
    inter = max(0, min(a[1], b[1]) - max(a[0], b[0]))
    return inter / (max(a[1], b[1]) - min(a[0], b[0])) if inter else 0.0


def score(rows, all_preds, cats, thr):
    """Per categoria: P/R/F1 con match IoU>=0.5 e stessa etichetta.
    Globale: 'recall di mascheramento' = span gold coperti >=60% da QUALSIASI span predetto."""
    tp, fp, fn = defaultdict(int), defaultdict(int), defaultdict(int)
    masked, total_gold, fp_any = 0, 0, 0
    cov_ok, cov_n = defaultdict(int), defaultdict(int)
    for ex, preds in zip(rows, all_preds):
        P = [p for p in preds if p["score"] >= thr]
        gold = [(s["start"], s["end"], s["label"]) for s in ex["spans"]]
        used = set()
        for g in gold:
            hit = None
            for k, p in enumerate(P):
                if k not in used and p["label"] == g[2] and iou((g[0], g[1]), (p["start"], p["end"])) >= 0.5:
                    hit = k
                    break
            if hit is None:
                fn[g[2]] += 1
            else:
                tp[g[2]] += 1
                used.add(hit)
            cov = sum(max(0, min(g[1], p["end"]) - max(g[0], p["start"])) for p in P)
            total_gold += 1
            cov_n[g[2]] += 1
            if cov >= 0.6 * (g[1] - g[0]):
                masked += 1
                cov_ok[g[2]] += 1
        for k, p in enumerate(P):
            if k not in used:
                fp[p["label"]] += 1
                if not any(min(g[1], p["end"]) > max(g[0], p["start"]) for g in gold):
                    fp_any += 1
    res = {}
    for c in cats:
        i = c["id"]
        P_ = tp[i] / (tp[i] + fp[i]) if tp[i] + fp[i] else 0.0
        R_ = tp[i] / (tp[i] + fn[i]) if tp[i] + fn[i] else float("nan")
        F_ = 2 * P_ * R_ / (P_ + R_) if P_ + R_ and R_ == R_ else float("nan")
        res[i] = (P_, R_, F_, tp[i] + fn[i], cov_ok[i] / cov_n[i] if cov_n[i] else float("nan"))
    return res, masked / max(total_gold, 1), fp_any


def cmd_eval(a):
    from gliner import GLiNER
    tax, cats, canon = load_tax(a.tax)
    rows = read_jsonl(Path(a.data) / "eval.jsonl")
    if a.limit:
        rows = rows[:a.limit]
    results = {}
    for mp in a.models.split(","):
        print(f"\n== {mp}")
        models = []
        for part in mp.split("+"):  # "A+B" = unione delle predizioni di due modelli
            m_ = GLiNER.from_pretrained(part)
            if a.device == "cpu" or (a.device in ("auto", None) and not __import__("torch").cuda.is_available()):
                m_ = m_.float()   # pesi fp16 (pack_models.py): su CPU si calcola in fp32
            if a.device and a.device != "auto":
                m_.to(a.device)
            models.append(m_)
        t0 = time.time()
        preds = []
        for ex in rows:
            allp, seen = [], set()
            for m_ in models:
                for p in predict_doc(m_, ex["text"], cats, canon, min(a.thresholds), a.group_size):
                    k = (p["start"], p["end"], p["label"])
                    if k not in seen:
                        seen.add(k)
                        allp.append(p)
            preds.append(allp)
        dt = time.time() - t0
        print(f"   {len(rows)} documenti in {dt:.1f}s ({1000 * dt / len(rows):.0f} ms/doc)")
        results[mp] = {thr: score(rows, preds, cats, thr) for thr in a.thresholds}
        for thr in a.thresholds:
            _, mr, fpa = results[mp][thr]
            print(f"   soglia {thr:.2f}: recall di mascheramento {mr:.1%}, falsi positivi fuori da span gold: {fpa}")
    thr = a.report_threshold
    names = list(results)
    print(f"\nPer categoria a soglia {thr} (P/R/F1 con etichetta giusta; mask = span coperto da QUALSIASI etichetta)")
    head = f"{'categoria':28s} {'n':>5s} " + " ".join(f"{m.replace('runs/', '').replace('/final', '')[:30]:>32s}" for m in names)
    print(head)
    for c in cats:
        i = c["id"]
        n = results[names[0]][thr][0][i][3]
        if not n:
            continue
        row = f"{i:28s} {n:5d} "
        for m in names:
            p, r, f, _, mk = results[m][thr][0][i]
            row += f"{p:5.2f}/{r:5.2f}/{f:5.2f} mask {mk:4.2f}    "
        print(row)


def cmd_diag(a):
    """Perche' una categoria va male? Classifica ogni span gold: ok / confine sbagliato /
    confuso con un'altra etichetta / mancato, e mostra i falsi positivi piu' frequenti."""
    from collections import Counter
    from gliner import GLiNER
    tax, cats, canon = load_tax(a.tax)
    rows = read_jsonl(Path(a.data) / "eval.jsonl")
    model = GLiNER.from_pretrained(a.model)
    if a.device and a.device != "auto":
        model.to(a.device)
    st = {c["id"]: Counter() for c in cats}
    conf = {c["id"]: Counter() for c in cats}
    ex_ = defaultdict(list)
    fps = Counter()
    for ex in rows:
        P = [p for p in predict_doc(model, ex["text"], cats, canon, a.threshold, a.group_size)]
        t = ex["text"]
        for g in ex["spans"]:
            gs, ge, gl = g["start"], g["end"], g["label"]
            ov = lambda p: max(0, min(ge, p["end"]) - max(gs, p["start"]))
            same = [p for p in P if p["label"] == gl and ov(p) > 0]
            if any(iou((gs, ge), (p["start"], p["end"])) >= 0.5 for p in same):
                k = "ok"
            elif same:
                k = "confine"
            else:
                other = [p for p in P if ov(p) >= 0.5 * (ge - gs)]
                if other:
                    k = "confusa"
                    conf[gl][max(other, key=ov)["label"]] += 1
                elif any(ov(p) > 0 for p in P):
                    k = "parziale_altra"
                else:
                    k = "mancata"
            st[gl][k] += 1
            if k != "ok" and len(ex_[(gl, k)]) < 3:
                near = [(t[p["start"]:p["end"]], p["label"]) for p in P if ov(p) > 0]
                ex_[(gl, k)].append((t[gs:ge], near))
        for p in P:
            if not any(min(g["end"], p["end"]) > max(g["start"], p["start"]) for g in ex["spans"]):
                fps[(p["label"], t[p["start"]:p["end"]])] += 1
    print(f"\nDiagnosi a soglia {a.threshold}: ok / confine (stessa etichetta, IoU<0.5) / confusa con altra etichetta / parziale / mancata")
    for c in cats:
        i, s_ = c["id"], st[c["id"]]
        n = sum(s_.values())
        if not n:
            continue
        top = ", ".join(f"{l}:{v}" for l, v in conf[i].most_common(2))
        print(f"{i:28s} n={n:4d}  ok {s_['ok']:4d}  confine {s_['confine']:4d}  confusa {s_['confusa']:4d} ({top})  parziale {s_['parziale_altra']:3d}  mancata {s_['mancata']:4d}")
    cs = set(a.cats.split(",")) if a.cats else set()
    for (gl, k), v in ex_.items():
        if gl in cs:
            print(f"\n[{gl} / {k}]")
            for gold, near in v:
                print(f"   gold {gold!r}  ->  modello: {near}")
    print("\nFalsi positivi piu' frequenti (fuori da ogni span gold):")
    for (l, tx), n in fps.most_common(25):
        print(f"  {n:4d}  {l:26s} {tx!r}")


def cmd_predict(a):
    from gliner import GLiNER
    tax, cats, canon = load_tax(a.tax)
    model = GLiNER.from_pretrained(a.model)
    if a.device and a.device != "auto":
        model.to(a.device)
    text = open(a.file, encoding="utf-8").read()
    # documenti lunghi: finestre di ~250 parole con sovrapposizione
    toks = words(text)
    W, S = 250, 200
    seen, out = set(), []
    for i in range(0, max(len(toks), 1), S):
        chunk = toks[i:i + W]
        if not chunk:
            break
        off = chunk[0][1]
        sub = text[off:chunk[-1][2]]
        for p in predict_doc(model, sub, cats, canon, a.threshold, a.group_size):
            key = (p["start"] + off, p["end"] + off, p["label"])
            if key not in seen:
                seen.add(key)
                out.append((p["start"] + off, p["end"] + off, p["label"], p["score"]))
        if i + W >= len(toks):
            break
    for s, e, l, sc in sorted(out):
        print(f"{l:26s} {sc:.2f}  {text[s:e]!r}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--tax", required=True)
        p.add_argument("--data", default="data")
        p.add_argument("--device", default="auto", help="auto | cuda | cpu")
        p.add_argument("--seed", type=int, default=7)

    p = sp.add_parser("prep"); common(p)
    p.add_argument("--copies", type=int, default=3); p.add_argument("--canonical-p", type=float, default=0.5)
    p = sp.add_parser("train"); common(p)
    p.add_argument("--base", default="urchade/gliner_multi-v2.1")
    p.add_argument("--out", default="runs/srh-v0.1")
    p.add_argument("--copies", type=int, default=3, help="copie del train con formulazioni di etichette diverse")
    p.add_argument("--canonical-p", type=float, default=0.5)
    p.add_argument("--epochs", type=int, default=2)
    p.add_argument("--max-steps", type=int, default=0)
    p.add_argument("--bs", type=int, default=16)
    p.add_argument("--lr", type=float, default=5e-6)
    p.add_argument("--others-lr", type=float, default=1e-5)
    p.add_argument("--save-steps", type=int, default=500)
    p.add_argument("--bf16", action="store_true")
    p = sp.add_parser("eval"); common(p)
    p.add_argument("--models", required=True, help="lista separata da virgole (HF id o cartelle)")
    p.add_argument("--thresholds", type=float, nargs="+", default=[0.3, 0.4, 0.5, 0.6])
    p.add_argument("--report-threshold", type=float, default=0.5)
    p.add_argument("--group-size", type=int, default=0, help="0 = tutte le etichette insieme; N = gruppi di N etichette")
    p.add_argument("--limit", type=int, default=0)
    p = sp.add_parser("diag"); common(p)
    p.add_argument("--model", required=True); p.add_argument("--threshold", type=float, default=0.5)
    p.add_argument("--group-size", type=int, default=0)
    p.add_argument("--cats", default="", help="categorie di cui stampare esempi, separate da virgola")
    p = sp.add_parser("predict"); common(p)
    p.add_argument("--model", required=True); p.add_argument("--file", required=True)
    p.add_argument("--threshold", type=float, default=0.4); p.add_argument("--group-size", type=int, default=0)
    a = ap.parse_args()
    {"prep": cmd_prep, "train": cmd_train, "eval": cmd_eval, "predict": cmd_predict, "diag": cmd_diag}[a.cmd](a)
