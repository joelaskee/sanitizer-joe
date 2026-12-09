#!/usr/bin/env python3
"""
omissis_core.py — cascata di sanitizzazione SRH (v5: detector SRH GLiNER, regola 'in dubbio maschera').

Livelli:
  1. regex con checksum      (CF, P.IVA, IBAN, email, telefono)          -> sempre attivo
  2. NER (modello HF)        (persone, indirizzi, ragioni sociali, ...)  -> opzionale
  2b. detector SRH (GLiNER fine-tuned, 1 o 2 modelli in unione, tassonomia studi professionali)
  3. passaggio semantico     (art. 9/10 GDPR via LLM locale OpenAI-compat) -> opzionale, DA PROVARE
  4. pulizia delle entità    (confini di parola, frammenti, anni soli, fusioni)
  5. segnaposto + vault      ([PERSONA_1], [CF_2], ...) reversibili
  6. controllo fughe         (nessun valore originale deve restare nel testo sanitizzato)

Uso:
  python omissis_core.py demo
  python omissis_core.py demo --ner DeepMount00/Italian_NER_XXL_v2 --device 0
  python omissis_core.py sanitize --file lettera.txt --vault pratica_rossi.json --ner DeepMount00/Italian_NER_XXL_v2
  python omissis_core.py restore  --file risposta_claude.txt --vault pratica_rossi.json
  Opzioni utili: --keep IMPORTO,DATA (etichette da NON mascherare; default IMPORTO)
                 --semantic-url http://localhost:8000/v1 --semantic-model NOME_MODELLO

Limiti noti della v0: nessuna coreferenza (il "Rossi" da solo riceve un segnaposto diverso
da "Mario Rossi", il che è sicuro ma perde il legame); vault in chiaro su disco (da cifrare);
il livello 3 non è stato ancora provato su un Qwen reale.
"""
import argparse, json, os, re, sys, urllib.error, urllib.request
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from .categorie import categorie_di, SEMPRE_ATTIVE


# ------------------------------------------------------------------ checksum
_CF_ODD = {**{str(i): v for i, v in enumerate([1, 0, 5, 7, 9, 13, 15, 17, 19, 21])},
           **dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                      [1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 2, 4, 18, 20, 11, 3, 6, 8, 12, 14, 16, 10, 22, 25, 24, 23]))}
_CF_EVEN = {**{str(i): i for i in range(10)}, **{c: i for i, c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ")}}


def cf_ok(cf):
    cf = cf.upper()
    s = sum(_CF_ODD[c] if i % 2 == 0 else _CF_EVEN[c] for i, c in enumerate(cf[:15]))
    return "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[s % 26] == cf[15]


def piva_ok(p):
    s = 0
    for i, ch in enumerate(p[:10]):
        n = int(ch)
        if i % 2 == 1:
            n = n * 2 - 9 if n * 2 > 9 else n * 2
        s += n
    return str((10 - s % 10) % 10) == p[10]


def iban_ok(iban):
    s = iban[4:] + iban[:4]
    return int("".join(str(int(c, 36)) for c in s.upper())) % 97 == 1


# ------------------------------------------------------------------ span
@dataclass
class Span:
    start: int
    end: int
    label: str
    source: str = "ner"      # regex | ner | semantic
    score: float = 1.0
    cats: frozenset = frozenset()   # categorie della tassonomia attribuite da tutti i rilevatori (vedi categorie.py)


PRIORITY = {"regex": 3, "semantic": 2, "srh": 1, "ner": 0}

RE_CF = re.compile(r"\b[A-Za-z]{6}\d{2}[A-EHLMPRSTa-ehlmprst]\d{2}[A-Za-z]\d{3}[A-Za-z]\b")
RE_PIVA = re.compile(r"\b\d{11}\b")
RE_IBAN = re.compile(r"\bIT\s?\d{2}\s?[A-Z]\s?(?:\d\s?){10}(?:[0-9A-Z]\s?){12}\b", re.I)
RE_TARGA = re.compile(r"\b[A-Z]{2}\s?\d{3}\s?[A-Z]{2}\b")
RE_LONGNUM = re.compile(r"(?<![\w.])\d{12,}(?!\w)")
RE_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
RE_TEL = re.compile(r"(?<![\w/])(?:\+39[\s.]?)?(?:3\d{2}|0\d{1,3})[\s./-]?\d{3,4}[\s./-]?\d{3,4}(?![\w/])")


def regex_spans(text):
    out = []
    # Per la sanitizzazione conta la recall: la forma basta, il checksum non è un requisito
    # (un CF con un errore di OCR deve comunque essere mascherato).
    for m in RE_CF.finditer(text):
        out.append(Span(m.start(), m.end(), "CF", "regex", 1.0 if cf_ok(m.group()) else 0.7))
    for m in RE_PIVA.finditer(text):
        before = text[max(0, m.start() - 25):m.start()].casefold()
        if piva_ok(m.group()) or re.search(r"p\.?\s?iva|partita\s+iva|\biva\b", before):
            out.append(Span(m.start(), m.end(), "PIVA", "regex"))
    for m in RE_IBAN.finditer(text):
        out.append(Span(m.start(), m.end(), "IBAN", "regex", 1.0 if iban_ok(re.sub(r"\s", "", m.group())) else 0.7))
    out += [Span(m.start(), m.end(), "TARGA", "regex") for m in RE_TARGA.finditer(text)]
    out += [Span(m.start(), m.end(), "ID_NUMERICO", "regex") for m in RE_LONGNUM.finditer(text)]
    out += [Span(m.start(), m.end(), "EMAIL", "regex") for m in RE_EMAIL.finditer(text)]
    out += [Span(m.start(), m.end(), "TELEFONO", "regex") for m in RE_TEL.finditer(text)]
    return out


# ------------------------------------------------------------------ normalizzazione etichette
TOKEN_MAP = {
    "FISCALE": "CF", "CF": "CF", "IVA": "PIVA", "PIVA": "PIVA", "IBAN": "IBAN",
    "EMAIL": "EMAIL", "MAIL": "EMAIL", "PEC": "EMAIL",
    "TELEFONO": "TELEFONO", "TELEPHONENUM": "TELEFONO", "PHONE": "TELEFONO", "CELLULARE": "TELEFONO",
    "FULLNAME": "PERSONA", "NOME": "PERSONA", "COGNOME": "PERSONA", "PERSONA": "PERSONA", "NAME": "PERSONA",
    "INDIRIZZO": "INDIRIZZO", "STREET": "INDIRIZZO", "BUILDINGNUM": "INDIRIZZO", "VIA": "INDIRIZZO",
    "CITTA": "CITTA", "CITY": "CITTA", "COMUNE": "CITTA", "LUOGO": "CITTA",
    "CAP": "CAP", "ZIPCODE": "CAP", "PROVINCIA": "PROVINCIA", "PROVINCE": "PROVINCIA",
    "DATA": "DATA", "DATE": "DATA",
    "ORG": "ORG", "RAGIONE": "ORG", "SOCIETA": "ORG",
    "IMPORTO": "IMPORTO", "AMOUNT": "IMPORTO",
    "TARGA": "TARGA", "CATASTO": "CATASTO", "CATASTALE": "CATASTO",
    "DOCID": "DOC_ID", "DOCUMENTO": "DOC_ID", "DOC": "DOC_ID",
}
SKIP_LABELS = {"TIME", "ORA"}          # etichette del modello da ignorare


def canon(label):
    u = re.sub(r"^[BI]-", "", label.upper())
    for tok in u.split("_"):
        if tok in TOKEN_MAP:
            return TOKEN_MAP[tok]
    return re.sub(r"[^A-Z0-9_]", "", u) or "ALTRO"


# ------------------------------------------------------------------ backend NER
def hf_ner(model_id, device=-1):
    from transformers import pipeline
    nlp = pipeline("token-classification", model=model_id, aggregation_strategy="simple", device=device)
    return lambda t: [Span(int(e["start"]), int(e["end"]), canon(e["entity_group"]), "ner", float(e["score"]))
                      for e in nlp(t)]



# ------------------------------------------------------------------ detector SRH (GLiNER fine-tuned)
# id categoria della tassonomia -> etichetta del core (dove coincide con le regex, per avere gli stessi segnaposto)
SRH_MAP = {"CODICE_FISCALE": "CF", "PARTITA_IVA": "PIVA", "IBAN": "IBAN", "EMAIL": "EMAIL", "PEC": "EMAIL",
           "TELEFONO": "TELEFONO", "TARGA": "TARGA", "PERSONA": "PERSONA", "INDIRIZZO": "INDIRIZZO",
           "ORGANIZZAZIONE": "ORG"}


def srh_detector(models, tax_path, threshold=0.4, profile="fiscale", device="auto", window=250, stride=200):
    """models: lista di percorsi/ID GLiNER (piu' di uno = unione). Regola di sicurezza: gli span di categorie con azione
    'mantieni' nel profilo vengono scartati, quelli 'maschera' restano; sulla stessa porzione di testo chi maschera vince
    (in clean_spans ogni span sovrapposto viene fuso e tutti i label non in 'keep' vengono mascherati)."""
    import yaml
    from gliner import GLiNER
    tax = yaml.safe_load(open(tax_path, encoding="utf-8"))
    cats = tax["categorie"]
    canon = {c["id"]: c["etichette"][0] for c in cats}
    inv = {v: k for k, v in canon.items()}
    action = {c["id"]: (c.get("profili") or {}).get(profile, "maschera") for c in cats}
    labels = list(canon.values())
    loaded = []
    for m in models:
        g = GLiNER.from_pretrained(m)
        if not (device or "").startswith("cuda"):
            g = g.float()        # pesi salvati in fp16 per il download: su CPU/MPS si calcola in fp32
        if device and device != "auto":
            g.to(device)
        loaded.append(g)
    rx = re.compile(r"\w+(?:[-_]\w+)*|\S")

    def run(text):
        toks = [(m.start(), m.end()) for m in rx.finditer(text)]
        spans, seen = [], set()
        for i in range(0, max(len(toks), 1), stride):
            chunk = toks[i:i + window]
            if not chunk:
                break
            off = chunk[0][0]
            sub = text[off:chunk[-1][1]]
            for g in loaded:
                for e in g.predict_entities(sub, labels, threshold=threshold, flat_ner=True):
                    cid = inv[e["label"]]      # nessun filtro qui: la scelta delle categorie si applica dopo la fusione
                    key = (e["start"] + off, e["end"] + off, cid)
                    if key in seen:
                        continue
                    seen.add(key)
                    spans.append(Span(key[0], key[1], SRH_MAP.get(cid, cid), "srh", float(e["score"]), frozenset({cid})))
            if i + window >= len(toks):
                break
        return spans
    return run

# ------------------------------------------------------------------ livello semantico (LLM locale) — DA PROVARE
SEM_PROMPT = (
    "Sei un assistente per la protezione dei dati di uno studio commercialista italiano. "
    "Dal testo seguente estrai le espressioni che rivelano dati di categoria particolare (art. 9 GDPR: salute, "
    "opinioni politiche, adesione sindacale, convinzioni religiose, orientamento sessuale, dati biometrici o genetici) "
    "o dati giudiziari (art. 10). Copia SOLO la parte minima che rivela il dato, ESATTAMENTE come compare nel testo (esempi: 'visite cardiologiche', 'CGIL', 'Partito Democratico'), senza la frase attorno e senza parole generiche come 'spese', 'quota', 'iscrizione', 'erogazione'. "
    'Rispondi SOLO con un array JSON: [{"testo": "...", "categoria": "SANITARIO|POLITICO|SINDACALE|RELIGIOSO|GIUDIZIARIO|ALTRO"}]. '
    "Se non c'è nulla, rispondi [].\n\nTESTO:\n"
)


def _chunks(text, max_chars=6000):
    parts, cur = [], ""
    for para in re.split(r"(?<=\n\n)", text):
        while len(para) > max_chars:                         # paragrafo enorme: taglio a frasi/spazi
            cut = para.rfind(". ", 0, max_chars) + 1 or para.rfind(" ", 0, max_chars) or max_chars
            parts.append(cur + para[:cut]); cur, para = "", para[cut:]
        if len(cur) + len(para) > max_chars and cur:
            parts.append(cur); cur = ""
        cur += para
    if cur.strip():
        parts.append(cur)
    return parts or [text]


def llm_semantic(base_url, model, api_key="none", timeout=180, max_chars=6000):
    def ask(chunk):
        body = json.dumps({
            "model": model, "temperature": 0, "max_tokens": 1500,
            "chat_template_kwargs": {"enable_thinking": False},     # Qwen3.x: niente ragionamento, solo la risposta
            "messages": [{"role": "user", "content": SEM_PROMPT + chunk}],
        }).encode()
        req = urllib.request.Request(base_url.rstrip("/") + "/chat/completions", data=body,
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                content = json.load(r)["choices"][0]["message"]["content"] or ""
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Endpoint semantico: HTTP {e.code}: {e.read().decode(errors='replace')[:300]}") from None
        content = re.sub(r"<think>.*?</think>", "", content, flags=re.S)
        m = re.search(r"\[.*\]", content, re.S)
        try:
            items = json.loads(m.group()) if m else []
        except json.JSONDecodeError:
            items = []
        return [(str(it.get("testo", "")), canon(str(it.get("categoria", "ALTRO"))))
                for it in (items if isinstance(items, list) else []) if isinstance(it, dict)]

    def run(text):
        found = {}
        for ch in _chunks(text, max_chars):
            for frag, cat in ask(ch):
                if len(frag.strip()) >= 3:
                    found.setdefault(frag.strip(), cat)
        spans = []
        for frag, cat in found.items():                      # ogni frammento viene mascherato in tutto il documento
            for mm in re.finditer(re.escape(frag), text):
                spans.append(Span(mm.start(), mm.end(), cat, "semantic"))
        return spans
    return run


# ------------------------------------------------------------------ pulizia delle entità
DIGIT_REQUIRED = {"TELEFONO", "CF", "PIVA", "IBAN", "CAP", "TARGA", "DOC_ID", "CATASTO", "ID_NUMERICO"}
PUBLIC_BODY = re.compile(r"^(agenzia delle entrate|agenzia del demanio|agenzia delle dogane|inps|inail|ministero|tribunale|"
                         r"guardia di finanza|camera di commercio|comune di|direzione provinciale|prefettura|questura|ispettorato)\b", re.I)
RE_FIELD_LABEL = re.compile(r"(?:indirizzo(?:\s+di)?\s+residenza|comune\s+(?:di\s+)?(?:residenza|nascita|emissione)|luogo\s+(?:di\s+)?nascita|"
                            r"data\s+(?:di\s+)?nascita|residenza|domicilio|indirizzo|sede\s+legale|sede|nato\s+a|nata\s+a|"
                            r"cognome|nome|cap)\b\s*[:\-]?\s+", re.I)
RE_SALUTATION = re.compile(r"^(spett\.?\s?le|egr\.?|gent\.?mo|gentile)\s+", re.I)
STOP = {"iva", "piva", "iban", "cf", "cod", "fisc", "spett", "spettle", "sig", "sigra", "dott", "dr", "via", "euro", "eur"}
RE_YEAR = re.compile(r"^(19|20)\d{2}$")
MERGE_LABELS = {"PERSONA", "ORG", "INDIRIZZO"}


def _norm_word(s):
    return re.sub(r"[^a-z0-9]", "", s.casefold())


def clean_spans(text, spans):
    out = []
    for sp in spans:
        if sp.label.upper() in SKIP_LABELS:
            continue
        lab = sp.label if sp.source == "srh" else canon(sp.label)
        sp = Span(sp.start, sp.end, lab, sp.source, sp.score, sp.cats or categorie_di(lab))
        s, e = sp.start, sp.end
        if sp.source != "regex":
            while s > 0 and text[s - 1].isalnum():          # allinea ai confini di parola
                s -= 1
            while e < len(text) and text[e].isalnum():
                e += 1
            while s < e and not text[s].isalnum():           # toglie punteggiatura ai bordi
                s += 1
            while e > s and not text[e - 1].isalnum() and text[e - 1] not in ")":
                e -= 1
        while e > s and text[e - 1].isspace():            # niente spazi ai bordi (anche per le regex)
            e -= 1
        while s < e and text[s].isspace():
            s += 1
        if sp.label == "ORG":
            m = RE_SALUTATION.match(text[s:e])
            if m:
                s += m.end()
        if sp.source != "regex":
            # etichette di campo finite dentro lo span (report a colonne): "Residenza   AVOLA", "Comune di nascita: NOTO"
            m = RE_FIELD_LABEL.match(text[s:e])
            if m and e - s > m.end():
                s += m.end()
        frag = text[s:e]
        if not any(c.isalnum() for c in frag) or len(frag) < 2:
            continue
        if sp.label in DIGIT_REQUIRED and not any(c.isdigit() for c in frag):
            continue
        if sp.label == "ORG" and PUBLIC_BODY.match(frag):
            continue
        if len(frag) == 2 and not any(c.isdigit() for c in frag):
            continue
        if sp.source != "regex":
            if _norm_word(frag) in STOP:
                continue
            if sp.label == "DATA" and (RE_YEAR.match(frag) or "imposta" in frag.casefold() or frag.casefold().startswith("periodo")):
                continue
        out.append(Span(s, e, sp.label, sp.source, sp.score, sp.cats))

    out.sort(key=lambda x: (x.start, -x.end))
    merged = []
    for sp in out:
        if merged:
            cur = merged[-1]
            overlap = sp.start < cur.end
            adjacent = (not overlap and sp.label == cur.label and sp.label in MERGE_LABELS
                        and text[cur.end:sp.start].strip() == "" and sp.start - cur.end <= 1)
            if overlap or adjacent:
                cur.cats = cur.cats | sp.cats          # in dubbio maschera: si conservano tutte le etichette
                if PRIORITY[sp.source] > PRIORITY[cur.source]:
                    cur.label, cur.source = sp.label, sp.source
                elif PRIORITY[sp.source] == PRIORITY[cur.source] and (sp.end - sp.start) > (cur.end - cur.start):
                    cur.label = sp.label
                cur.end = max(cur.end, sp.end)
                continue
        merged.append(sp)
    return merged


# ------------------------------------------------------------------ vault e segnaposto
TITLES = {"dott", "dottssa", "dottor", "dottoressa", "dr", "dra", "sig", "sigra", "sigg", "signor", "signora", "ing",
          "avv", "prof", "profssa", "geom", "rag", "arch", "il", "la", "lo", "l", "marito", "moglie"}


class Vault:
    """Segnaposto reversibili. Le persone con nome e cognome in forme diverse ('Mario Rossi', 'ROSSI MARIO',
    'il Rossi') ricevono lo stesso numero con un suffisso per ogni variante: [PERSONA_2], [PERSONA_2a], [PERSONA_2b].
    Il ripristino restituisce la forma originale di ogni variante."""

    def __init__(self):
        self.rev, self.fwd = {}, {}
        self.count = defaultdict(int)
        self.entities = []                   # persone: {"id": n, "tokens": set, "v": numero di varianti}

    @staticmethod
    def _key(label, value):
        v = re.sub(r"\s+", " ", value.strip()).casefold()
        if label in {"CF", "PIVA", "IBAN", "TELEFONO"}:
            v = re.sub(r"[\s./-]", "", v)
        return f"{label}|{v}"

    @staticmethod
    def _tokens(value):
        toks = (re.sub(r"[^a-z0-9\u00e0-\u00ff]", "", t) for t in value.casefold().split())
        return {t for t in toks if len(t) > 1 and t not in TITLES}

    def _persona(self, value, key):
        toks = self._tokens(value)
        linkable = toks and not (len(toks) == 1 and len(next(iter(toks))) < 3)
        matches = [e for e in self.entities if linkable and (toks <= e["tokens"] or e["tokens"] <= toks)]
        if len(matches) == 1:                # un solo candidato: stessa persona; ambiguo: persona nuova
            e = matches[0]
            e["tokens"] |= toks
            e["v"] += 1
            ph = f"[PERSONA_{e['id']}{chr(96 + min(e['v'], 26))}]"
        else:
            self.count["PERSONA"] += 1
            self.entities.append({"id": self.count["PERSONA"], "tokens": set(toks), "v": 0})
            ph = f"[PERSONA_{self.count['PERSONA']}]"
        self.fwd[key], self.rev[ph] = ph, value
        return ph

    def placeholder(self, label, value):
        k = self._key(label, value)
        if k in self.fwd:
            return self.fwd[k]
        if label == "PERSONA":
            return self._persona(value, k)
        self.count[label] += 1
        ph = f"[{label}_{self.count[label]}]"
        self.fwd[k], self.rev[ph] = ph, value
        return ph

    def to_dict(self):
        ents = [{"id": e["id"], "tokens": sorted(e["tokens"]), "v": e["v"]} for e in self.entities]
        return {"rev": self.rev, "fwd": self.fwd, "count": dict(self.count), "entities": ents}

    @classmethod
    def from_dict(cls, d):
        v = cls()
        v.rev, v.fwd = dict(d["rev"]), dict(d["fwd"])
        v.count = defaultdict(int, d["count"])
        v.entities = [{"id": e["id"], "tokens": set(e["tokens"]), "v": e["v"]} for e in d.get("entities", [])]
        return v

    def save(self, path):
        Path(path).write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        os.chmod(path, 0o600)

    @classmethod
    def load(cls, path):
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def anonymize(text, spans, vault, keep=frozenset({"IMPORTO"})):
    todo = [sp for sp in sorted(spans, key=lambda x: x.start) if sp.label not in keep]
    def val(sp):
        v = text[sp.start:sp.end]
        return re.sub(r"\s{2,}", " ", v).strip() if "  " in v or "\n" in v else v   # niente spazi da impaginazione a colonne
    reps = [(sp.start, sp.end, vault.placeholder(sp.label, val(sp))) for sp in todo]   # numeri in ordine di apparizione
    for st, en, ph in reversed(reps):
        text = text[:st] + ph + text[en:]
    return text


_ID = r"[A-Za-z][A-Za-z0-9_]*?_\d+[a-z]?"
RE_PH = re.compile(r"\[\s*(" + _ID + r"(?:\s*[,;/&]\s*" + _ID + r")*)\s*\]", re.I)   # anche piu' segnaposto nella stessa parentesi
RE_ONE = re.compile(r"^([A-Za-z][A-Za-z0-9_]*?)_(\d+)([a-z]?)$", re.I)


def restore(text, vault):
    orphans = []

    def sub(m):
        parts = re.split(r"(\s*[,;/&]\s*)", m.group(1))
        out, ok = [], True
        for part in parts:
            mo = RE_ONE.match(part.strip())
            if not mo:                      # separatore
                out.append(part)
                continue
            ph = f"[{mo.group(1).upper()}_{mo.group(2)}{mo.group(3).lower()}]"
            if ph in vault.rev:
                out.append(vault.rev[ph])
            else:
                orphans.append(ph)
                ok = False
        return "".join(out) if ok else m.group()
    return RE_PH.sub(sub, text), orphans


def leak_check(sanitized, vault, min_len=4):
    low = sanitized.casefold()
    return [v for v in vault.rev.values() if len(v) >= min_len and v.casefold() in low]


# ------------------------------------------------------------------ coreferenza delle persone
def propagate_persone(text, spans):
    """In dubbio maschera: se 'ROSSI MARIO' e' una persona, ogni altra occorrenza maiuscola di 'Rossi' o 'Mario'
    (es. 'Il Rossi ha la tessera...') riceve lo stesso trattamento. Sceglie la sicurezza: puo' mascherare anche omonimi."""
    toks = set()
    for sp in spans:
        if sp.label == "PERSONA":
            for t in re.findall(r"\w+", text[sp.start:sp.end]):
                if len(t) >= 4 and t.casefold() not in TITLES:
                    toks.add(t.casefold())
    new = []
    for m in re.finditer(r"\w+", text):
        w = m.group()
        if w.casefold() in toks and (w[0].isupper() or len(w) >= 5) and not any(sp.start <= m.start() and m.end() <= sp.end for sp in spans):
            new.append(Span(m.start(), m.end(), "PERSONA", "srh", 0.5, frozenset({"PERSONA"})))
    return clean_spans(text, spans + new) if new else spans


MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]


def _date_parts(v):
    m = re.search(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)", v)
    if m:
        return int(m.group(3)), int(m.group(2)), int(m.group(1))
    m = re.search(r"(?<!\d)(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})(?!\d)", v)
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    m = re.search(r"(?<!\d)(\d{1,2})\s+(" + "|".join(MESI) + r")\s+(\d{4})", v, re.I)
    if m:
        return int(m.group(1)), MESI.index(m.group(2).lower()) + 1, int(m.group(3))
    return None


def _date_regexes(d, mo, y):
    return [rf"(?<!\d){d:02d}[/.\-]{mo:02d}[/.\-]{y}(?!\d)", rf"(?<!\d){d}[/.\-]{mo}[/.\-]{y}(?!\d)",
            rf"(?<!\d){y}-{mo:02d}-{d:02d}(?!\d)", rf"(?<!\d){d}\s+{MESI[mo - 1]}\s+{y}"]


def propagate_values(text, spans):
    """Ogni valore gia' mascherato viene cercato ancora nel documento (maiuscole/minuscole indifferenti) e le date di nascita
    anche nelle altre scritture (24/05/1978, 1978-05-24, 24 maggio 1978): i report estratti ripetono i dati in forma 'normalizzata'."""
    new = []
    covered = lambda a, b: any(sp.start <= a and b <= sp.end for sp in spans + new)
    seen = set()
    for sp in spans:
        val = text[sp.start:sp.end]
        if sp.label == "PERSONA" or len(val) < 4 or (sp.label, val.casefold()) in seen:
            continue
        seen.add((sp.label, val.casefold()))
        pats = [re.escape(val)]
        if sp.label == "DATA_NASCITA":
            parts = _date_parts(val)
            if parts and 1 <= parts[1] <= 12:
                pats += _date_regexes(*parts)
                # derivati dalla nascita (es. scadenza della carta d'identita' nello stesso giorno e mese): stesso giorno/mese, anno qualsiasi
                d, mo = parts[0], parts[1]
                pats += [rf"(?<!\d){d:02d}[/.\-]{mo:02d}[/.\-]\d{{4}}(?!\d)", rf"(?<!\d)\d{{4}}-{mo:02d}-{d:02d}(?!\d)",
                         rf"(?<!\d){d}\s+{MESI[mo - 1]}\s+\d{{4}}"]
        for pat in pats:
            for m in re.finditer(pat, text, re.I):
                if not covered(m.start(), m.end()):
                    new.append(Span(m.start(), m.end(), sp.label, "srh", 0.5, sp.cats))
    return clean_spans(text, spans + new) if new else spans


# ------------------------------------------------------------------ pipeline
RE_FULLDATE = re.compile(r"(?<!\d)(?:\d{1,2}[/.\-]\d{1,2}[/.\-]\d{4}|\d{4}-\d{1,2}-\d{1,2})(?!\d)|(?<!\d)\d{1,2}\s+(?:" + "|".join(MESI) + r")\s+\d{4}", re.I)


def _norm(t):
    return re.sub(r"\s+", " ", t).strip(" .,;:()[]\"'").casefold()


def select_spans(text, spans, selected=None, mai=()):
    """Separa gli span da mascherare da quelli lasciati in chiaro per scelta (categorie spente o elenco 'mai')."""
    mai = {_norm(m) for m in mai if _norm(m)}
    keep, chiaro = [], []
    for sp in spans:
        cats = sp.cats or categorie_di(sp.label)
        if _norm(text[sp.start:sp.end]) in mai:
            chiaro.append(sp); continue
        if selected is None or cats & SEMPRE_ATTIVE or cats & selected:
            keep.append(sp)
        else:
            chiaro.append(sp)
    return keep, chiaro


def sempre_spans(text, sempre=()):
    out = []
    for term in sempre:
        term = term.strip()
        if len(term) < 2:
            continue
        for m in re.finditer(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, re.I):
            out.append(Span(m.start(), m.end(), "TERMINE_UTENTE", "regex", 1.0, frozenset({"TERMINE_UTENTE"})))
    return out


def sanitize(text, vault, ner=None, semantic=None, keep=frozenset({"IMPORTO"}), srh=None, strict_dates=False,
             config=None, return_chiaro=False):
    """config: {"selezionate": [id categorie] (None = tutte), "mai": [termini], "sempre": [termini]}"""
    config = config or {}
    sel = config.get("selezionate")
    selected = None if sel is None else frozenset(sel)
    if selected is not None and "DATE_TUTTE" in selected:
        strict_dates = True
    spans = regex_spans(text)
    if strict_dates:        # modalita' prudente: ogni data completa e' mascherata (rilascio, scadenze, atti...)
        spans += [Span(m.start(), m.end(), "DATA", "regex") for m in RE_FULLDATE.finditer(text)]
    spans += sempre_spans(text, config.get("sempre", ()))
    if ner:
        spans += ner(text)
    if srh:
        spans += srh(text)
    if semantic:
        spans += semantic(text)
    spans, chiaro = select_spans(text, clean_spans(text, spans), selected, config.get("mai", ()))
    spans = propagate_values(text, propagate_persone(text, spans))
    mai = {_norm(m) for m in config.get("mai", ()) if _norm(m)}
    spans = [sp for sp in spans if _norm(text[sp.start:sp.end]) not in mai]
    out = anonymize(text, spans, vault, keep)
    if return_chiaro:
        return out, spans, leak_check(out, vault), chiaro
    return out, spans, leak_check(out, vault)


DEMO = ("Spett.le Edil Toscana S.r.l., P.IVA 01114601006, in riferimento all'avviso bonario del periodo d'imposta 2024 "
        "il sig. Mario Rossi, nato a Lucca il 12/03/1971, codice fiscale RSSMRA71C12E715S, residente in Via Roma 12, Lucca, "
        "chiede il rimborso di 8.261 euro sull'IBAN IT60X0542811101000000123456. Contatti: mario.rossi@pec.it, +39 333 123 4567. "
        "Si allegano le spese sanitarie per visite cardiologiche e la quota di iscrizione alla CGIL.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["demo", "sanitize", "restore"])
    ap.add_argument("--file"); ap.add_argument("--vault", default="vault.json")
    ap.add_argument("--ner", help="ID Hugging Face del modello NER (omesso: solo regex)")
    ap.add_argument("--device", type=int, default=-1)
    ap.add_argument("--semantic-url"); ap.add_argument("--semantic-model")
    ap.add_argument("--srh", help="modello/i SRH GLiNER, separati da '+' per l'unione (es. runs/srh-v0.2/final+runs/srh-v0.3/final)")
    ap.add_argument("--tax", default="tassonomia_studi_professionali_v0.1.yaml")
    ap.add_argument("--srh-threshold", type=float, default=0.4)
    ap.add_argument("--profile", default="fiscale", choices=["fiscale", "payroll"])
    ap.add_argument("--srh-device", default="auto")
    ap.add_argument("--keep", default="IMPORTO", help="etichette da non mascherare, separate da virgola")
    a = ap.parse_args()

    if a.cmd == "restore":
        text, orph = restore(Path(a.file).read_text(encoding="utf-8"), Vault.load(a.vault))
        print(text)
        if orph:
            print(f"\n[ATTENZIONE] segnaposto non in vault: {orph}", file=sys.stderr)
        return

    ner = hf_ner(a.ner, a.device) if a.ner else None
    srh = srh_detector(a.srh.split("+"), a.tax, a.srh_threshold, a.profile, a.srh_device) if a.srh else None
    sem = llm_semantic(a.semantic_url, a.semantic_model) if a.semantic_url else None
    keep = frozenset(x.strip().upper() for x in a.keep.split(",") if x.strip())
    text = DEMO if a.cmd == "demo" else Path(a.file).read_text(encoding="utf-8")
    vault = Vault.load(a.vault) if (a.cmd == "sanitize" and Path(a.vault).exists()) else Vault()
    out, spans, leaks = sanitize(text, vault, ner, sem, keep, srh)
    vault.save(a.vault)
    print(out)
    print("\n--- entità trovate ---", file=sys.stderr)
    for sp in spans:
        print(f"{sp.label:26s} {sp.source:8s} {sp.score:.2f} {text[sp.start:sp.end]!r}", file=sys.stderr)
    if leaks:
        print(f"\n[ATTENZIONE] possibili fughe nel testo sanitizzato: {leaks}", file=sys.stderr)
    if a.cmd == "demo":
        back, orph = restore(out, vault)
        print(f"\nRoundtrip ripristino identico all'originale (tranne le parti non mascherate): {back == text}", file=sys.stderr)


if __name__ == "__main__":
    main()
