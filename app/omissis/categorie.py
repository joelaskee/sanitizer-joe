"""Categorie che l'utente puo' attivare o disattivare, raggruppate per la scheda di configurazione.

Principio: i rilevatori lavorano SEMPRE su tutte le categorie; la scelta si applica dopo la fusione degli span.
Uno span si maschera se ALMENO UNA delle sue categorie e' attiva, o se contiene una categoria sconosciuta (ALTRO).
"""
import yaml

EXTRA = {
    "ID_NUMERICO": ("Numeri lunghi", "Qualsiasi numero di 12 o piu' cifre (tessera sanitaria, cartelle, codici interni)."),
    "DATE_TUTTE": ("Tutte le date", "Maschera ogni data completa, anche rilascio, scadenze e fatture (modalita' prudente)."),
}
SEMPRE_ATTIVE = {"ALTRO", "TERMINE_UTENTE"}       # mai disattivabili
SPENTE_DI_DEFAULT = {"DATE_TUTTE"}

GRUPPI = [
    ("nomi", "Nomi di persona", ["PERSONA"]),
    ("anagrafica", "Nascita e indirizzi", ["DATA_NASCITA", "LUOGO_NASCITA", "INDIRIZZO"]),
    ("contatti", "Contatti", ["EMAIL", "PEC", "TELEFONO"]),
    ("codici", "Codici e documenti", ["CODICE_FISCALE", "PARTITA_IVA", "DOCUMENTO_IDENTITA", "TARGA", "ID_NUMERICO"]),
    ("aziende", "Aziende e registri", ["ORGANIZZAZIONE", "REA_ISCRIZIONE", "CODICE_SDI"]),
    ("pratiche", "Pratiche, catasto, previdenza", ["PROTOCOLLO_PRATICA", "DATI_CATASTALI", "POSIZIONE_PREVIDENZIALE"]),
    ("bancari", "Dati bancari", ["IBAN", "NUMERO_CARTA"]),
    ("economici", "Dati economici", ["RETRIBUZIONE", "REDDITO_PATRIMONIO", "DEBITO_PIGNORAMENTO"]),
    ("famiglia", "Situazione familiare", ["SITUAZIONE_FAMILIARE"]),
    ("art9", "Dati particolari (art. 9 GDPR)", ["SALUTE", "INVALIDITA_DISABILITA", "SINDACATO", "OPINIONE_POLITICA",
                                               "CONVINZIONE_RELIGIOSA", "ORIGINE_ETNICA", "ORIENTAMENTO_SESSUALE",
                                               "DATI_BIOMETRICI_GENETICI"]),
    ("art10", "Dati giudiziari e contenziosi", ["PROCEDIMENTO_PENALE", "CONTENZIOSO", "PROCEDURA_CONCORSUALE",
                                                "PROVVEDIMENTO_DISCIPLINARE"]),
    ("riservato", "Riservato aziendale", ["RISERVATO_AZIENDALE"]),
    ("date", "Tutte le date (modalità prudente)", ["DATE_TUTTE"]),
]
SENSIBILI = {"art9", "art10"}           # togliere questi gruppi chiede conferma

NOMI = {"PERSONA": "Nomi e cognomi", "DATA_NASCITA": "Data di nascita", "LUOGO_NASCITA": "Luogo di nascita",
        "INDIRIZZO": "Indirizzi", "EMAIL": "E-mail", "PEC": "PEC", "TELEFONO": "Telefoni",
        "CODICE_FISCALE": "Codice fiscale", "PARTITA_IVA": "Partita IVA", "DOCUMENTO_IDENTITA": "Documenti d'identità",
        "TARGA": "Targhe", "ORGANIZZAZIONE": "Nomi di aziende e studi", "REA_ISCRIZIONE": "REA e iscrizioni ad albi",
        "CODICE_SDI": "Codice SDI", "PROTOCOLLO_PRATICA": "Protocolli, cartelle, avvisi", "DATI_CATASTALI": "Dati catastali",
        "POSIZIONE_PREVIDENZIALE": "Matricole INPS/INAIL", "IBAN": "IBAN e conti", "NUMERO_CARTA": "Carte di pagamento",
        "RETRIBUZIONE": "Retribuzioni", "REDDITO_PATRIMONIO": "Redditi e patrimonio", "DEBITO_PIGNORAMENTO": "Debiti e pignoramenti",
        "SITUAZIONE_FAMILIARE": "Situazione familiare", "SALUTE": "Salute", "INVALIDITA_DISABILITA": "Invalidità e L. 104",
        "SINDACATO": "Sindacato", "OPINIONE_POLITICA": "Opinioni politiche", "CONVINZIONE_RELIGIOSA": "Religione",
        "ORIGINE_ETNICA": "Origine etnica", "ORIENTAMENTO_SESSUALE": "Orientamento sessuale",
        "DATI_BIOMETRICI_GENETICI": "Dati biometrici e genetici", "PROCEDIMENTO_PENALE": "Procedimenti penali",
        "CONTENZIOSO": "Contenziosi e cause", "PROCEDURA_CONCORSUALE": "Fallimenti e concordati",
        "PROVVEDIMENTO_DISCIPLINARE": "Provvedimenti disciplinari", "RISERVATO_AZIENDALE": "Informazioni riservate dell'azienda"}

# etichette di regex / Qwen / NER generico -> categorie della tassonomia
ETICHETTE = {"CF": {"CODICE_FISCALE"}, "PIVA": {"PARTITA_IVA"}, "IBAN": {"IBAN"}, "TARGA": {"TARGA"},
             "ID_NUMERICO": {"ID_NUMERICO"}, "EMAIL": {"EMAIL", "PEC"}, "TELEFONO": {"TELEFONO"}, "DATA": {"DATE_TUTTE"},
             "PERSONA": {"PERSONA"}, "ORG": {"ORGANIZZAZIONE"}, "INDIRIZZO": {"INDIRIZZO"},
             "SANITARIO": {"SALUTE", "INVALIDITA_DISABILITA"}, "POLITICO": {"OPINIONE_POLITICA"}, "SINDACALE": {"SINDACATO"},
             "RELIGIOSO": {"CONVINZIONE_RELIGIOSA"}, "GIUDIZIARIO": {"PROCEDIMENTO_PENALE", "CONTENZIOSO"},
             "TERMINE_UTENTE": {"TERMINE_UTENTE"}}


def categorie_di(label):
    return frozenset(ETICHETTE.get(label, {label} if label in NOMI or label in EXTRA else {"ALTRO"}))


def tutte():
    return [c for _, _, cs in GRUPPI for c in cs]


def predefinite():
    return [c for c in tutte() if c not in SPENTE_DI_DEFAULT]


def catalogo(tax_path):
    """Struttura per la scheda: gruppi -> categorie con nome, descrizione ed esempi."""
    try:
        tax = {c["id"]: c for c in yaml.safe_load(open(tax_path, encoding="utf-8"))["categorie"]}
    except Exception:
        tax = {}
    out = []
    for gid, nome, cs in GRUPPI:
        cats = []
        for c in cs:
            t = tax.get(c, {})
            desc = (t.get("definizione") or EXTRA.get(c, ("", ""))[1] or "").strip()
            es = [str(x) for x in (t.get("esempi_si") or [])[:3]]
            cats.append({"id": c, "nome": NOMI.get(c) or EXTRA.get(c, (c,))[0], "descrizione": desc, "esempi": es})
        out.append({"id": gid, "nome": nome, "sensibile": gid in SENSIBILI, "categorie": cats})
    return {"gruppi": out, "predefinite": predefinite()}


def controlla(tax_path):
    """Ogni categoria della tassonomia deve stare in esattamente un gruppo."""
    ids = [c["id"] for c in yaml.safe_load(open(tax_path, encoding="utf-8"))["categorie"]]
    t = tutte()
    manca = [i for i in ids if i not in t]
    doppie = sorted({c for c in t if t.count(c) > 1})
    if manca or doppie:
        raise ValueError(f"Gruppi incoerenti con la tassonomia: mancano {manca}, doppie {doppie}")
