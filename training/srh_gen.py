#!/usr/bin/env python3
"""
srh_gen.py - dataset sintetico per GLiNER a partire dalla tassonomia SRH.

Sottocomandi
  qwen   chiede al Qwen locale (vLLM) frasi-modello con segnaposto e span marcati
  build  riempie i template con valori sintetici validi e scrive train/eval JSONL
  show   stampa qualche esempio annotato (per controllo a occhio)

Sintassi dei template
  {CODICE_FISCALE}      segnaposto strutturato: il valore (valido) lo genera questo script
  {PERSONA#1}           come sopra, ma lo stesso valore si ripete per tutta la frase (#1, #2...)
  <<SALUTE|terapia oncologica>>   span semantico scritto dal template (o da Qwen)
  {SALUTE}              span semantico preso da un elenco di frasi minime (con split train/eval)

Split train/eval: per TEMPLATE (hash del testo), non per esempio. Anche le frasi
semantiche sono divise tra train ed eval. La valutazione misura quindi la
generalizzazione a contesti e formulazioni mai visti, ma resta SINTETICA:
il numero vero lo da' solo un gold set di documenti reali.

Uso
  python srh_gen.py build --tax tassonomia_studi_professionali_v0.1.yaml --out data/
  python srh_gen.py qwen  --tax ... --url http://localhost:28002/v1 --model Qwen/Qwen3.8-27B-FP8 --out data/templates_qwen.jsonl
  python srh_gen.py build --tax ... --qwen data/templates_qwen.jsonl --out data/
"""
import argparse, hashlib, json, random, re, string, sys, urllib.request
from collections import Counter, defaultdict
from pathlib import Path

import yaml

# ----------------------------------------------------------------------
# Tokenizzazione identica allo splitter di default di GLiNER
# ----------------------------------------------------------------------
WORD_RE = re.compile(r"\w+(?:[-_]\w+)*|\S")


def words(text):
    return [(m.group(), m.start(), m.end()) for m in WORD_RE.finditer(text)]


# ----------------------------------------------------------------------
# Generatori di valori sintetici (validi dove esiste un checksum)
# ----------------------------------------------------------------------
NOMI = """Mario Giulia Luca Francesca Marco Chiara Andrea Sara Paolo Elena Giuseppe Anna Stefano Laura Alessandro
Valentina Davide Martina Simone Silvia Matteo Federica Roberto Alessia Fabio Elisa Claudio Monica Massimo Cristina
Daniele Barbara Giorgio Michela Antonio Roberta Franco Paola Enrico Serena Riccardo Ilaria Lorenzo Giovanna Nicola
Patrizia Salvatore Carla Pietro Daniela Vincenzo Antonella Emanuele Beatrice Gianluca Teresa Tommaso Lucia Filippo
Marta Gabriele Rosa Diego Irene Sergio Debora Carlo Angela Ivan Noemi Bruno Alice Renato Veronica""".split()
COGNOMI = ['Rossi', 'Russo', 'Ferrari', 'Esposito', 'Bianchi', 'Romano', 'Colombo', 'Ricci', 'Marino', 'Greco', 'Bruno', 'Gallo', 'Conti', 'De Luca', 'Mancini', 'Costa', 'Giordano', 'Rizzo', 'Lombardi', 'Moretti', 'Barbieri', 'Fontana', 'Santoro', 'Mariani', 'Rinaldi', 'Caruso', 'Ferrara', 'Galli', 'Martini', 'Leone', 'Longo', 'Gentile', 'Martinelli', 'Vitale', 'Lombardo', 'Serra', 'Coppola', 'De Santis', "D'Angelo", 'Marchetti', 'Parisi', 'Villa', 'Conte', 'Ferraro', 'Ferri', 'Fabbri', 'Bianco', 'Marini', 'Grasso', 'Valentini', 'Messina', 'Sala', 'De Angelis', 'Gatti', 'Pellegrini', 'Palumbo', 'Sanna', 'Farina', 'Rizzi', 'Monti', 'Cattaneo', 'Morelli', 'Amato', 'Silvestri', 'Mazza', 'Testa', 'Grassi', 'Pellegrino', 'Carbone', 'Giuliani', 'Benedetti', 'Barone', 'Rossetti', 'Caputo', 'Montanari', 'Guidi', 'Pagano', 'Bellini', 'Neri', 'Piras', 'Fiore', 'Orlando', 'Falaschi', 'Tonelli', 'Baldi', 'Masi', 'Bartoli', 'Mugnaini']
SOST = """Gamma Alfa Beta Delta Omega Nuova Italiana Toscana Padana Meridionale Adriatica Tirrenica Moderna Eco Tecno
Edil Metal Agri Logistica Trasporti Servizi Costruzioni Meccanica Tessile Alimentare Plast Elettro Idro Digital""".split()
COMUNI = ['Roma', 'Milano', 'Napoli', 'Torino', 'Palermo', 'Genova', 'Bologna', 'Firenze', 'Bari', 'Catania', 'Venezia', 'Verona', 'Messina', 'Padova', 'Trieste', 'Brescia', 'Parma', 'Taranto', 'Prato', 'Modena', 'Reggio Calabria', 'Reggio Emilia', 'Perugia', 'Livorno', 'Ravenna', 'Cagliari', 'Foggia', 'Rimini', 'Salerno', 'Ferrara', 'Sassari', 'Latina', 'Monza', 'Siracusa', 'Pescara', 'Bergamo', "Forli'", 'Trento', 'Vicenza', 'Terni', 'Bolzano', 'Novara', 'Piacenza', 'Ancona', 'Andria', 'Arezzo', 'Udine', 'Cesena', 'Lecce', 'Pesaro', 'La Spezia', 'Pistoia', 'Lucca', 'Pisa', 'Empoli', 'Siena', 'Grosseto', 'Massa', 'Carrara', 'Viareggio', 'Cuneo', 'Asti', 'Como', 'Varese', 'Lodi', 'Pavia', 'Cremona', 'Mantova', 'Treviso', 'Belluno', 'Rovigo', 'Savona', 'Imperia', 'Aosta']
PROV = "RM MI NA TO PA GE BO FI BA CT VE VR ME PD TS BS PR TA PO MO RC PG LI RA CA FG RN SA FE SS LT MB SR PE BG FC TN VI TR BZ NO PC AN AR UD LE PT LU PI SI GR MS SP CN AT CO VA".split()
VIE = ["Roma", "Garibaldi", "Mazzini", "dei Mille", "Verdi", "Dante Alighieri", "Cavour", "Marconi", "della Repubblica",
       "XX Settembre", "Matteotti", "Gramsci", "Giovanni XXIII", "del Lavoro", "Leopardi", "Manzoni", "Fratelli Cervi",
       "della Libertà", "San Francesco", "Vittorio Veneto", "dell'Industria", "Dei Mulini", "Tevere", "Aldo Moro"]
TIPOVIA = ["via", "Via", "viale", "Viale", "piazza", "Piazza", "corso", "Corso", "largo", "via"]
MESI = "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre".split()
DOM = ["gmail.com", "libero.it", "outlook.it", "yahoo.it", "hotmail.it", "tiscali.it", "icloud.com", "alice.it"]
PECDOM = ["pec.it", "legalmail.it", "arubapec.it", "pec.cgn.it", "postacert.it"]


def cap_(rng):
    return str(rng.randint(10, 98)) + "".join(str(rng.randint(0, 9)) for _ in range(3))


def _name(rng):
    return rng.choice(NOMI)


def _surname(rng):
    return rng.choice(COGNOMI)


def g_persona(rng):
    n, c = _name(rng), _surname(rng)
    r = rng.random()
    if r < 0.50:
        return f"{n} {c}"
    if r < 0.62:
        return f"{c.upper()} {n.upper()}"
    if r < 0.72:
        return f"{c} {n}"
    if r < 0.80:
        return f"{n[0]}. {c}"
    if r < 0.90:
        return c
    return f"{n} {c}"


def g_azienda(rng):
    c, s = _surname(rng), rng.choice(SOST)
    forma = rng.choice(["S.r.l.", "srl", "SRL", "S.p.A.", "SpA", "snc", "S.n.c.", "S.a.s.", "sas", "S.r.l.s."])
    r = rng.random()
    if r < 0.25:
        return f"{c} {forma}"
    if r < 0.40:
        return f"Fratelli {c} {forma}"
    if r < 0.55:
        return f"{c} & Figli {forma}"
    if r < 0.70:
        return f"{s} {rng.choice(['Trasporti','Costruzioni','Servizi','Meccanica','Alimentari','Logistica','Tessile'])} {forma}"
    if r < 0.85:
        return f"Officine {c} {forma}"
    return f"{s} {c} {forma}"


CF_ODD = {**dict(zip("0123456789", [1, 0, 5, 7, 9, 13, 15, 17, 19, 21])),
          **dict(zip(string.ascii_uppercase, [1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 2, 4, 18, 20, 11, 3, 6, 8, 12, 14, 16, 10, 22, 25, 24, 23]))}


def cf_check(c15):
    s = 0
    for i, ch in enumerate(c15):
        if i % 2 == 0:
            s += CF_ODD[ch]
        else:
            s += int(ch) if ch.isdigit() else ord(ch) - 65
    return string.ascii_uppercase[s % 26]


def g_cf(rng):
    cons = "BCDFGHJKLMNPQRSTVWXYZ"
    base = "".join(rng.choice(cons + "AEIOU") for _ in range(6)) if rng.random() < 0.3 else "".join(rng.choice(cons) for _ in range(6))
    yy = f"{rng.randint(40, 99):02d}"
    mm = rng.choice("ABCDEHLMPRST")
    dd = rng.randint(1, 28) + (40 if rng.random() < 0.5 else 0)
    cc = rng.choice("ABCDEFGHILMZ") + f"{rng.randint(1, 999):03d}"
    c15 = f"{base}{yy}{mm}{dd:02d}{cc}"
    cf = c15 + cf_check(c15)
    return cf.lower() if rng.random() < 0.08 else cf


def g_piva(rng):
    d = [rng.randint(0, 9) for _ in range(7)] + [int(x) for x in f"{rng.randint(1, 100):03d}"]
    s = 0
    for i, x in enumerate(d):
        if i % 2 == 0:
            s += x
        else:
            y = 2 * x
            s += y - 9 if y > 9 else y
    d.append((10 - s % 10) % 10)
    p = "".join(map(str, d))
    r = rng.random()
    return "IT" + p if r < 0.15 else (p if r < 0.85 else p)


def g_iban(rng):
    abi = "".join(str(rng.randint(0, 9)) for _ in range(5))
    cab = "".join(str(rng.randint(0, 9)) for _ in range(5))
    conto = "".join(rng.choice(string.digits) for _ in range(12))
    bban = rng.choice(string.ascii_uppercase) + abi + cab + conto
    rearr = bban + "IT00"
    num = "".join(str(int(ch, 36)) for ch in rearr)
    chk = 98 - int(num) % 97
    iban = f"IT{chk:02d}{bban}"
    return " ".join(iban[i:i + 4] for i in range(0, len(iban), 4)) if rng.random() < 0.5 else iban


def g_carta(rng):
    d = [rng.choice([4, 5])] + [rng.randint(0, 9) for _ in range(14)]
    s = 0
    for i, x in enumerate(reversed(d)):
        if i % 2 == 0:
            y = 2 * x
            s += y - 9 if y > 9 else y
        else:
            s += x
    d.append((10 - s % 10) % 10)
    p = "".join(map(str, d))
    return " ".join(p[i:i + 4] for i in range(0, 16, 4)) if rng.random() < 0.6 else p


def g_targa(rng):
    L = "ABCDEFGHJKLMNPRSTVWXYZ"
    t = rng.choice(L) + rng.choice(L) + f"{rng.randint(0, 999):03d}" + rng.choice(L) + rng.choice(L)
    return f"{t[:2]} {t[2:5]} {t[5:]}" if rng.random() < 0.2 else t


def g_email(rng):
    n, c = _name(rng).lower(), _surname(rng).lower().replace("'", "").replace(" ", "")
    return rng.choice([f"{n}.{c}", f"{n[0]}{c}", f"{c}.{n}", f"{n}{c}{rng.randint(1, 99)}"]) + "@" + rng.choice(DOM)


def g_pec(rng):
    c = _surname(rng).lower().replace("'", "").replace(" ", "")
    return rng.choice([f"{c}srl", f"studio.{c}", f"{c}.{rng.choice(['spa','snc','sas'])}", f"{c}"]) + "@" + rng.choice(PECDOM)


def g_telefono(rng):
    r = rng.random()
    if r < 0.5:
        return f"3{rng.randint(20, 99)} {rng.randint(1000000, 9999999)}"
    if r < 0.7:
        return f"+39 3{rng.randint(20, 99)} {rng.randint(1000000, 9999999)}"
    if r < 0.9:
        return f"0{rng.randint(2, 99)} {rng.randint(100000, 9999999)}"
    return f"3{rng.randint(20, 99)}{rng.randint(1000000, 9999999)}"


def g_documento(rng):
    L = string.ascii_uppercase
    r = rng.random()
    if r < 0.4:
        return rng.choice(L) + rng.choice(L) + f"{rng.randint(0, 99999):05d}" + rng.choice(L) + rng.choice(L)
    if r < 0.7:
        return rng.choice("ABCDEFGHJKLMNPRSTUVXYZ") + rng.choice(L) + f"{rng.randint(0, 9999999):07d}"
    return "U" + str(rng.randint(1, 9)) + rng.choice(L) + f"{rng.randint(0, 99999):05d}" + rng.choice(L)


def g_rea(rng):
    return f"{rng.choice(PROV)}-{rng.randint(10000, 2999999)}"


def g_sdi(rng):
    return "".join(rng.choice(string.ascii_uppercase + string.digits) for _ in range(7))


def g_catasto(rng):
    f, p, s = rng.randint(1, 120), rng.randint(1, 1500), rng.randint(1, 60)
    return rng.choice([f"foglio {f}, particella {p}, subalterno {s}", f"Fg. {f} Part. {p} Sub. {s}",
                       f"foglio {f} mappale {p} sub {s}", f"fg. {f}, p.lla {p}, sub. {s}"])


def g_protocollo(rng):
    r = rng.random()
    if r < 0.35:
        return "".join(str(rng.randint(0, 9)) for _ in range(17)) + "-" + f"{rng.randint(1, 999999):06d}"
    if r < 0.65:
        return "0" + "".join(str(rng.randint(0, 9)) for _ in range(16))
    if r < 0.85:
        return f"T{rng.choice('FRX')}{rng.randint(1, 3)} {rng.randint(1, 99999):05d}/{rng.randint(2019, 2025)}"
    return f"{rng.randint(1, 99999)}/{rng.randint(2019, 2025)}"


def g_matricola(rng):
    r = rng.random()
    if r < 0.4:
        return "".join(str(rng.randint(0, 9)) for _ in range(10))
    if r < 0.7:
        return "".join(str(rng.randint(0, 9)) for _ in range(8))
    return f"{rng.randint(1, 999999):06d}"


def g_data_nascita(rng):
    d, m, y = rng.randint(1, 28), rng.randint(1, 12), rng.randint(1945, 2003)
    r = rng.random()
    if r < 0.5:
        return f"{d:02d}/{m:02d}/{y}"
    if r < 0.8:
        return f"{d} {MESI[m - 1]} {y}"
    return f"{d:02d}-{m:02d}-{y}"


def g_comune(rng):
    c = rng.choice(COMUNI)
    return f"{c} ({rng.choice(PROV)})" if rng.random() < 0.3 else c


def g_indirizzo(rng):
    via = f"{rng.choice(TIPOVIA)} {rng.choice(VIE)} {rng.randint(1, 200)}" + (rng.choice(["/A", "/B", " int. 3", ""]) if rng.random() < 0.3 else "")
    r = rng.random()
    if r < 0.4:
        return via
    if r < 0.75:
        return f"{via}, {cap_(rng)} {rng.choice(COMUNI)}"
    return f"{via}, {rng.choice(COMUNI)}"


def _eur(rng, lo, hi, decimals=None):
    v = rng.randint(lo, hi)
    s = f"{v:,}".replace(",", ".")
    if rng.random() < 0.3 if decimals is None else decimals:
        s += f",{rng.randint(0, 99):02d}"
    return rng.choice([f"{s} euro", f"{s} euro", f"€ {s}", f"{s} €", f"{s} euro lordi"])


def g_imp_retribuzione(rng):
    return _eur(rng, 900, 95000)


def g_imp_reddito(rng):
    return _eur(rng, 1500, 400000)


GEN = {"persona": g_persona, "azienda": g_azienda, "cf": g_cf, "piva": g_piva, "iban": g_iban, "carta": g_carta,
       "targa": g_targa, "email": g_email, "pec": g_pec, "telefono": g_telefono, "documento": g_documento,
       "rea": g_rea, "sdi": g_sdi, "catasto": g_catasto, "protocollo": g_protocollo, "matricola": g_matricola,
       "data_nascita": g_data_nascita, "comune": g_comune, "indirizzo": g_indirizzo,
       "importo_generico": lambda r: _eur(r, 120, 250000), "importo_retribuzione": g_imp_retribuzione, "importo_reddito": g_imp_reddito}

# ----------------------------------------------------------------------
# Frasi minime per le categorie semantiche (lo SPAN e' la parte minima rivelatrice)
# Servono come base: la varieta' vera arriva dai template generati da Qwen.
# ----------------------------------------------------------------------
FRASI = {
    "SALUTE": ["terapia oncologica", "chemioterapia", "visite cardiologiche", "ciclo di radioterapia", "intervento chirurgico al ginocchio",
               "ricovero presso l'Ospedale San Luca", "ricovero ospedaliero", "infortunio sul lavoro", "certificato di malattia",
               "diabete di tipo 2", "gravidanza a rischio", "maternita' anticipata", "periodo di malattia", "sedute di fisioterapia",
               "trattamento psichiatrico", "dialisi", "patologia cronica", "spese mediche", "visita specialistica oculistica",
               "esami diagnostici", "riabilitazione post-operatoria", "depressione", "burn-out certificato", "malattia professionale",
               "ictus", "terapia del dolore", "malattia oncologica", "ricovero in day hospital", "congedo per cure"],
    "INVALIDITA_DISABILITA": ["legge 104 art. 3 comma 3", "permessi della legge 104", "invalidita' civile al 75%", "invalidita' al 100%",
                              "categorie protette", "assunzione obbligatoria L. 68/99", "disabilita' grave", "handicap grave",
                              "permessi 104 per assistenza alla madre", "indennita' di accompagnamento", "riconoscimento di invalidita'",
                              "invalidita' civile", "collocamento mirato", "assegno di invalidita'", "lavoratore disabile"],
    "SINDACATO": [], "OPINIONE_POLITICA": [], "CONVINZIONE_RELIGIOSA": [],  # riempite dai dizionari
    "ORIGINE_ETNICA": ["di etnia rom", "appartenente alla minoranza sinti", "origine etnica rom", "minoranza etnica", "di origine africana"],
    "ORIENTAMENTO_SESSUALE": ["unione civile", "rettifica dell'attribuzione di sesso", "convivente dello stesso sesso",
                              "orientamento omosessuale", "transizione di genere", "unito civilmente"],
    "DATI_BIOMETRICI_GENETICI": ["rilevazione presenze con impronta digitale", "impronta digitale", "riconoscimento facciale in ingresso",
                                 "test genetico", "dati biometrici", "lettore di impronte", "badge biometrico", "profilo genetico"],
    "PROCEDIMENTO_PENALE": ["condannato per bancarotta fraudolenta", "indagato per evasione fiscale", "sentenza di patteggiamento",
                            "procedimento penale in corso", "carichi pendenti", "condanna definitiva", "rinvio a giudizio",
                            "imputato di truffa", "indagato per riciclaggio", "casellario giudiziale non pulito", "arresti domiciliari",
                            "decreto penale di condanna", "reato di false fatturazioni", "sequestro preventivo", "precedenti penali"],
    "CONTENZIOSO": ["causa di lavoro contro l'ex dipendente", "ricorso alla Corte di Giustizia Tributaria", "decreto ingiuntivo",
                    "sentenza del Tribunale di Lucca", "accertamento con adesione", "ricorso al giudice del lavoro",
                    "contenzioso tributario", "causa civile per inadempimento", "impugnazione del licenziamento",
                    "atto di citazione", "conciliazione in sede sindacale", "appello contro la sentenza", "vertenza con l'ex socio",
                    "opposizione a decreto ingiuntivo", "contenzioso con l'Agenzia delle Entrate"],
    "PROCEDURA_CONCORSUALE": ["liquidazione giudiziale", "concordato preventivo", "composizione negoziata della crisi", "sovraindebitamento",
                              "fallimento", "accordo di ristrutturazione dei debiti", "liquidazione controllata", "concordato in continuita'",
                              "procedura di insolvenza", "amministrazione straordinaria"],
    "PROVVEDIMENTO_DISCIPLINARE": ["contestazione disciplinare", "licenziamento per giusta causa", "sospensione di tre giorni",
                                   "licenziamento disciplinare", "dimissioni per giusta causa", "richiamo scritto", "sanzione disciplinare",
                                   "licenziamento per giustificato motivo oggettivo", "procedimento disciplinare", "multa disciplinare",
                                   "lettera di contestazione", "sospensione dal servizio"],
    "RISERVATO_AZIENDALE": ["trattativa riservata per la cessione del ramo d'azienda", "due diligence in corso", "marginalita' del 31% sulla linea B",
                            "sconto riservato al cliente principale", "piano industriale 2026-2029 non pubblico", "offerta vincolante per l'acquisizione",
                            "progetto di fusione riservato", "accordo di esclusiva con il fornitore chiave", "listino riservato distributori",
                            "operazione di LBO in preparazione", "valutazione dell'azienda ai fini della cessione"],
    "DEBITO_PIGNORAMENTO": ["pignoramento del quinto", "cessione del quinto dello stipendio", "pignoramento presso terzi", "debito verso l'Agenzia Riscossione",
                            "delegazione di pagamento", "protesto cambiario", "cartelle esattoriali non pagate", "piano di rientro rateale",
                            "segnalazione in centrale rischi", "ipoteca sull'immobile", "fermo amministrativo"],
    "SITUAZIONE_FAMILIARE": ["assegno di mantenimento per i figli", "separazione consensuale", "divorzio", "due figli a carico", "affidamento condiviso",
                             "eredita' della madre", "successione del padre", "separato dal 2022", "assegno divorzile", "coniuge a carico",
                             "figlio minore a carico", "dichiarazione di successione", "assegno per il mantenimento del coniuge"],
}
SIGLE_SIND = ["CGIL", "CISL", "UIL", "UGL", "USB", "COBAS", "CISAL", "FIOM", "FIM", "UILM", "FILCAMS", "FISASCAT", "UILTuCS", "FLC", "FILT", "FP CGIL", "FNP CISL", "UILCA", "FABI", "FISAC", "CUB", "SGB", "FILLEA", "FENEAL"]
PARTITI = ["Partito Democratico", "PD", "Movimento 5 Stelle", "M5S", "Fratelli d'Italia", "Lega", "Forza Italia", "Alleanza Verdi e Sinistra", "Azione", "Italia Viva", "+Europa", "Noi Moderati", "Rifondazione Comunista", "Sinistra Italiana"]
CONFESSIONI = ["Chiesa Valdese", "Chiesa cattolica", "Unione Comunita' Ebraiche Italiane", "Unione Chiese cristiane avventiste", "Assemblee di Dio in Italia", "Chiesa evangelica luterana", "Unione Buddhista Italiana", "Unione Induista Italiana", "UCEBI", "comunita' islamica"]


def build_phrases(tax):
    P = {k: list(v) for k, v in FRASI.items()}
    for s in SIGLE_SIND:
        P["SINDACATO"] += [s, f"tessera {s}", f"trattenuta sindacale {s}", f"iscritto alla {s}", f"delegato RSU {s}", f"delega sindacale {s}"]
    P["SINDACATO"] += ["tessera sindacale", "trattenuta sindacale", "quota sindacale", "contributo sindacale", "delegato sindacale", "rappresentante RSU"]
    for p in PARTITI:
        P["OPINIONE_POLITICA"] += [p, f"iscritto al {p}", f"2 per mille a favore di {p}", f"candidato per {p}"]
    P["OPINIONE_POLITICA"] += ["consigliere comunale", "candidato alle elezioni regionali", "assessore comunale", "indennita' di carica di consigliere regionale", "2 per mille a un partito politico", "militante di partito"]
    for c in CONFESSIONI:
        P["CONVINZIONE_RELIGIOSA"] += [f"8 per mille alla {c}", f"8 per mille a favore della {c}", c, f"contributo alla {c}"]
    P["CONVINZIONE_RELIGIOSA"] += ["festivita' ebraiche", "pastore della comunita' evangelica", "ministro di culto", "festa del sacrificio", "pratica religiosa", "ramadan"]
    for cat in tax["categorie"]:  # aggiunge esempi_si brevi del file YAML
        if cat["id"] in P:
            for e in cat.get("esempi_si", []):
                if len(e.split()) <= 6 and e not in P[cat["id"]]:
                    P[cat["id"]].append(e)
    return P


def is_eval_str(s, mod):
    return int(hashlib.md5(s.encode()).hexdigest(), 16) % mod == 0


# ----------------------------------------------------------------------
# Template seed (scritti a mano). Servono a partire subito; Qwen aggiunge varieta'.
# ----------------------------------------------------------------------
SEED = [
    # --- email / note allo studio
    "Buongiorno, sono {PERSONA#1}, codice fiscale {CODICE_FISCALE}. Vi allego la documentazione per il 730. Il mio recapito e' {TELEFONO}.",
    "Gentile dottore, le invio i dati della societa' {ORGANIZZAZIONE#1}, partita IVA {PARTITA_IVA}, con sede in {INDIRIZZO}.",
    "Spett.le studio, in allegato la visura camerale di {ORGANIZZAZIONE}, REA {REA_ISCRIZIONE}, PEC {PEC}. Codice destinatario {CODICE_SDI}.",
    "Il sottoscritto {PERSONA}, nato a {LUOGO_NASCITA} il {DATA_NASCITA} e residente in {INDIRIZZO}, dichiara quanto segue.",
    "Per il rimborso indicare l'IBAN {IBAN} intestato a {PERSONA}. Per chiarimenti scrivere a {EMAIL}.",
    "Il cliente {PERSONA#1} (CF {CODICE_FISCALE}) ha ricevuto la cartella n. {PROTOCOLLO_PRATICA} e chiede una rateizzazione.",
    "Promemoria telefonata: richiamare {PERSONA} al {TELEFONO} per la dichiarazione dei redditi, entro il 30 settembre.",
    "L'auto aziendale targata {TARGA} e' assegnata a {PERSONA} come fringe benefit. Cfr. art. 51 TUIR.",
    "Il documento di identita' n. {DOCUMENTO_IDENTITA} di {PERSONA} risulta scaduto, richiedere copia aggiornata.",
    "Allego visura catastale dell'immobile di proprieta' di {PERSONA}: {DATI_CATASTALI}, categoria A/2.",
    "Pagamento con carta {NUMERO_CARTA} intestata a {PERSONA}, scadenza 12/28.",
    "La ricevuta di invio telematico, protocollo {PROTOCOLLO_PRATICA}, e' stata trasmessa all'Agenzia delle Entrate per conto di {ORGANIZZAZIONE}.",
    # --- payroll
    "Lettera di assunzione: {PERSONA} (CF {CODICE_FISCALE}), assunto a tempo indeterminato con CCNL Commercio, livello 4, RAL {RETRIBUZIONE}.",
    "Cedolino di {PERSONA}, matricola {POSIZIONE_PREVIDENZIALE}: retribuzione lorda {RETRIBUZIONE}, trattenuta sindacale {SINDACATO}.",
    "Il dipendente {PERSONA} ha presentato un {SALUTE} dal 3 al 17 marzo; la retribuzione del mese e' di {RETRIBUZIONE}.",
    "Si comunica che il lavoratore {PERSONA#1} beneficia di {INVALIDITA_DISABILITA} e ha diritto a tre giorni di permesso mensili.",
    "Busta paga di {PERSONA}: stipendio netto {RETRIBUZIONE}, IBAN di accredito {IBAN}, {DEBITO_PIGNORAMENTO} in corso.",
    "Il sig. {PERSONA} ha chiesto il congedo per {SALUTE} e la sospensione della {SINDACATO}.",
    "Oggetto: {PROVVEDIMENTO_DISCIPLINARE} nei confronti di {PERSONA}, matricola {POSIZIONE_PREVIDENZIALE}, dipendente di {ORGANIZZAZIONE}.",
    "La societa' {ORGANIZZAZIONE} comunica a {PERSONA} il {PROVVEDIMENTO_DISCIPLINARE} a decorrere dal primo del mese.",
    "Posizione INPS {POSIZIONE_PREVIDENZIALE} dell'azienda {ORGANIZZAZIONE}: DM10 del primo trimestre regolarmente versato.",
    "Il lavoratore {PERSONA} e' iscritto alla {SINDACATO} e ha delegato la trattenuta in busta paga.",
    "Dati del dipendente: {PERSONA}, nato il {DATA_NASCITA} a {LUOGO_NASCITA}, residente in {INDIRIZZO}, telefono {TELEFONO}.",
    "Per la rilevazione presenze l'azienda usa {DATI_BIOMETRICI_GENETICI}: serve l'informativa a {PERSONA} e agli altri dipendenti.",
    "La dipendente {PERSONA} ha comunicato {SALUTE}: si chiede l'anticipo dell'astensione obbligatoria.",
    # --- fiscale
    "Pratica 730 di {PERSONA#1}: reddito complessivo {REDDITO_PATRIMONIO}, spese mediche per {SALUTE}, 8 per mille a favore della {CONVINZIONE_RELIGIOSA}.",
    "Nella dichiarazione di {PERSONA} il 2 per mille e' destinato a {OPINIONE_POLITICA} e le detrazioni per familiari a carico riguardano {SITUAZIONE_FAMILIARE}.",
    "Il contribuente {PERSONA}, CF {CODICE_FISCALE}, ha un reddito di {REDDITO_PATRIMONIO} e una {CONTENZIOSO} con l'Agenzia delle Entrate.",
    "Il conto corrente di {PERSONA} presenta un saldo di {REDDITO_PATRIMONIO}; segnalato {DEBITO_PIGNORAMENTO}.",
    "Si segnala che il socio {PERSONA} risulta in {PROCEDIMENTO_PENALE}: valutare le ricadute sull'incarico di amministratore.",
    "La {PROCEDURA_CONCORSUALE} di {ORGANIZZAZIONE} (P.IVA {PARTITA_IVA}) comporta la sospensione dei versamenti.",
    "Nota per il bilancio: {RISERVATO_AZIENDALE} che riguarda {ORGANIZZAZIONE}; riservato ai soli soci.",
    "Il sig. {PERSONA} e' in {SITUAZIONE_FAMILIARE}: aggiornare le detrazioni nella dichiarazione dei redditi.",
    "In sede di successione, {PERSONA#1} dichiara che {SITUAZIONE_FAMILIARE} e che l'immobile {DATI_CATASTALI} rientra nell'asse ereditario.",
    "Il cliente {PERSONA} informa lo studio di {CONTENZIOSO}; allega la sentenza n. {PROTOCOLLO_PRATICA}.",
    "L'amministratore {PERSONA} e' stato oggetto di {PROCEDIMENTO_PENALE} e ha chiesto un incontro sulla governance di {ORGANIZZAZIONE}.",
    "Nel verbale di assemblea di {ORGANIZZAZIONE}, il socio {PERSONA} ha riferito di {RISERVATO_AZIENDALE}.",
    "Verbale: il consigliere {PERSONA} e' {OPINIONE_POLITICA} e si astiene dalla delibera sul contributo al comune.",
    "Il sig. {PERSONA} e' titolare di {INVALIDITA_DISABILITA}; richiedere le detrazioni e l'esenzione del bollo sul veicolo {TARGA}.",
    "Il richiedente {PERSONA} dichiara una {ORIENTAMENTO_SESSUALE} e chiede di aggiornare lo stato di famiglia.",
    "Il lavoratore {PERSONA} ha richiesto i permessi per {CONVINZIONE_RELIGIOSA} come da accordo aziendale.",
    "Il dossier del sig. {PERSONA} riporta {ORIGINE_ETNICA}; trattare con le cautele previste dal GDPR.",
    # --- NEGATIVI: solo enti pubblici, norme, importi generici, date, CCNL (nessuna entita')
    "Il termine per il versamento dell'IRES e' il 30 novembre; l'aliquota ordinaria e' del 24% ai sensi del DPR 917/86.",
    "L'Agenzia delle Entrate ha pubblicato la circolare sul regime forfettario: il limite di ricavi e' di 85.000 euro.",
    "Il CCNL Commercio prevede per il livello 4 il minimo tabellare aggiornato; l'INPS ha indicato le nuove soglie contributive.",
    "Si ricorda che, ai sensi dell'art. 2358 c.c., la societa' non puo' accordare prestiti per l'acquisto di proprie azioni.",
    "La Corte di Giustizia Tributaria ha chiarito che il termine di decadenza per l'accertamento e' di cinque anni.",
    "Il Ministero dell'Economia e delle Finanze ha prorogato al 31 ottobre la scadenza della comunicazione periodica.",
    "Per le prestazioni di malattia l'INPS eroga l'indennita' secondo l'art. 2110 c.c. e i contratti collettivi applicabili.",
    "La legge 104 prevede tre giorni di permesso retribuito al mese, secondo le condizioni stabilite dalla norma.",
    "Le sezioni unite hanno stabilito che il licenziamento per giusta causa richiede la proporzionalita' della sanzione.",
    "Il codice tributo 1001 si usa per le ritenute sui redditi di lavoro dipendente; il modello F24 va presentato in via telematica.",
    "La fattura n. 482 della {ORGANIZZAZIONE} e' di {IMPORTO_GENERICO} e il versamento dell'IVA e' di {IMPORTO_GENERICO}: scadenza 16 del mese.",
    "Il modello F24 del primo trimestre riporta imposte per {IMPORTO_GENERICO}; l'Agenzia delle Entrate accetta il pagamento rateale.",
    "Il fatturato 2024 della {ORGANIZZAZIONE} e' stato di {IMPORTO_GENERICO}, con un utile ante imposte di {IMPORTO_GENERICO} (dato di bilancio depositato).",
    "Il preventivo dello studio per la tenuta della contabilita' e' di {IMPORTO_GENERICO} annui, oltre IVA e cassa previdenziale.",
    "La sede operativa della {ORGANIZZAZIONE} si trova a {COMUNE_GENERICO}; l'assemblea dei soci e' convocata per il {DATA_GENERICA}.",
    "Il termine per la presentazione scade il {DATA_GENERICA}; l'ufficio di {COMUNE_GENERICO} resta aperto fino alle 17.",
    "Il contribuente puo' presentare istanza entro il {DATA_GENERICA} presso la Direzione provinciale di {COMUNE_GENERICO}.",
    "La riunione si terra' a {COMUNE_GENERICO} il {DATA_GENERICA} alle ore 10, presso la sede del cliente {ORGANIZZAZIONE}.",
    "{PERSONA} lavora presso lo stabilimento di {COMUNE_GENERICO} dal {DATA_GENERICA}; contratto a tempo indeterminato.",
    "Il CEO della {ORGANIZZAZIONE} ha approvato il bilancio; il CFO e il direttore del personale hanno firmato la relazione.",
    "Il responsabile amministrativo e il presidente del collegio sindacale hanno convocato i soci per il {DATA_GENERICA}.",
    "L'amministratore delegato, il direttore generale e il revisore legale non hanno rilevato anomalie nel bilancio.",
    "Il Codice della crisi d'impresa disciplina la liquidazione giudiziale e il concordato preventivo come strumenti generali.",
    "La scadenza del 16 marzo riguarda il versamento dell'IVA relativa al quarto trimestre; la sede dell'Agenzia di Milano e' aperta al pubblico.",
    "La legge sulle unioni civili (L. 76/2016) e la normativa sul 5 per mille si applicano secondo le istruzioni ministeriali.",
    "Il sindacato e' un soggetto della contrattazione collettiva; le relazioni sindacali sono disciplinate dal CCNL.",
]

DOC_TIPI = ["email di un cliente al commercialista", "nota interna dello studio", "lettera di assunzione", "note di un cedolino paga",
            "verbale di assemblea di societa'", "pratica per la dichiarazione dei redditi", "ricevuta di versamento F24", "visura camerale",
            "lettera di contestazione al dipendente", "email del consulente del lavoro al datore di lavoro", "nota integrativa al bilancio",
            "comunicazione dell'INPS", "promemoria di una telefonata", "relazione per un finanziamento", "scheda anagrafica cliente",
            "richiesta di certificazione unica", "contratto di lavoro", "mail di un dipendente all'ufficio paghe", "perizia di stima"]
REGISTRI = ["formale", "colloquiale", "telegrafico, con abbreviazioni", "burocratico", "scritto di fretta, con qualche refuso"]

UNLAB = {"IMPORTO_GENERICO": "importo_generico", "COMUNE_GENERICO": "comune_generico", "DATA_GENERICA": "data_generica"}


def g_data_generica(rng):
    d, m, y = rng.randint(1, 28), rng.randint(1, 12), rng.randint(2022, 2027)
    return rng.choice([f"{d:02d}/{m:02d}/{y}", f"{d} {MESI[m - 1]} {y}", f"{d:02d}.{m:02d}.{y}"])


GEN["comune_generico"] = lambda r: r.choice(COMUNI)
GEN["data_generica"] = g_data_generica

TAG_RE = re.compile(r"<<([A-Z_0-9]+)\|(.+?)>>|\{([A-Z_0-9]+)(?:#(\w+))?\}")


def template_ids(t):
    return [m.group(1) or m.group(3) for m in TAG_RE.finditer(t)]


def render(template, tax_ids, cat_gen, phrases, split, rng):
    """-> (testo, [(start,end,label)]); lancia KeyError se un id non e' in tassonomia."""
    out, spans, memo, pos = [], [], {}, 0
    cur = 0
    for m in TAG_RE.finditer(template):
        out.append(template[pos:m.start()])
        cur += len(template[pos:m.start()])
        if m.group(1):  # <<ID|testo>>
            lab, val = m.group(1), m.group(2)
        else:
            lab, key = m.group(3), m.group(4)
            if lab not in tax_ids and lab not in UNLAB:
                raise KeyError(lab)
            mk = (lab, key)
            if key and mk in memo:
                val = memo[mk]
            else:
                g = UNLAB[lab] if lab in UNLAB else cat_gen[lab]
                if g.startswith("frase_"):
                    pool = [p for p in phrases[lab] if is_eval_str(p, 5) == (split == "eval")] or phrases[lab]
                    val = rng.choice(pool)
                else:
                    val = GEN[g](rng)
                if key:
                    memo[mk] = val
        out.append(val)
        if lab not in UNLAB:  # valore che resta in chiaro: nessuno span
            spans.append((cur, cur + len(val), lab))
        cur += len(val)
        pos = m.end()
    out.append(template[pos:])
    return "".join(out), spans


def quality_reject(t, cat, phr_multi):
    """Motivo di scarto per i template di Qwen, o None."""
    ids = template_ids(t)
    if ("RETRIBUZIONE" in ids or "REDDITO_PATRIMONIO" in ids) and "PERSONA" not in ids:
        return "importo personale senza persona"       # importi di imprese = IMPORTO_GENERICO (in chiaro)
    if "LUOGO_NASCITA" in ids and not re.search(r"\bnat[oa]\b|nascita|nasc\.", TAG_RE.sub(" ", t), re.I):
        return "luogo di nascita senza contesto di nascita"
    if cat != "NEG":                                    # frase sensibile non marcata = etichetta mancante
        rest = TAG_RE.sub(" ", t).lower()
        if any(p in rest for p in phr_multi):
            return "frase sensibile non marcata"
    return None


def load_templates(tax_ids, seed=True, qwen_path=None, phrases=None, audit=None):
    T, rej = [], Counter()
    if seed:
        T += [(t, "SEED") for t in SEED]
    if qwen_path:
        multi = sorted({p.lower() for v in (phrases or {}).values() for p in v if len(p.split()) >= 2})
        for line in open(qwen_path, encoding="utf-8"):
            try:
                r = json.loads(line)
                why = quality_reject(r["text"], r.get("cat", ""), multi)
                if not why and audit is not None and audit.get(r["text"]) is False:
                    why = "bocciato dall'audit"
                if why:
                    rej[why] += 1
                else:
                    T.append((r["text"], r.get("cat", "")))
            except Exception:
                pass
    ok = []
    for t, _ in T:
        try:
            if all(i in tax_ids or i in UNLAB for i in template_ids(t)):
                ok.append(t)
        except Exception:
            pass
    if rej:
        print("template scartati dai filtri:", dict(rej))
    return list(dict.fromkeys(ok))


def cmd_build(a):
    tax = yaml.safe_load(open(a.tax, encoding="utf-8"))
    cats = tax["categorie"]
    tax_ids = {c["id"] for c in cats}
    cat_gen = {c["id"]: c["gen"] for c in cats}
    phrases = build_phrases(tax)
    for c in cats:
        if c["gen"].startswith("frase_") and not phrases.get(c["id"]):
            print(f"[!] nessuna frase per {c['id']}", file=sys.stderr)
    audit = None
    if a.audit:
        audit = {}
        for l in open(a.audit, encoding="utf-8"):
            r = json.loads(l)
            audit[r["text"]] = r["ok"]
    tpls = load_templates(tax_ids, not a.no_seed, a.qwen, phrases, audit)
    ev = {t for t in tpls if is_eval_str(t, 10)}
    for cid in sorted(tax_ids):  # ogni categoria con >=2 template ne ha almeno uno in eval
        cand = sorted((t for t in tpls if cid in template_ids(t)), key=lambda t: hashlib.md5(t.encode()).hexdigest())
        if len(cand) >= 2 and not any(t in ev for t in cand):
            ev.add(cand[0])
    split_t = {"train": [t for t in tpls if t not in ev], "eval": [t for t in tpls if t in ev]}
    if len(tpls) < 300:
        print("[!] pochi template: l'eval sintetico non e' significativo finche' non generi i template con Qwen (comando qwen)")
    print(f"template: {len(tpls)} (train {len(split_t['train'])}, eval {len(split_t['eval'])})")
    if not split_t["eval"]:
        sys.exit("nessun template in eval: aggiungi template (--qwen) o cambia seed")
    rng = random.Random(a.seed)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for split, n in (("train", a.n_train), ("eval", a.n_eval)):
        pool = split_t[split]
        by_cat = defaultdict(list)
        for t in pool:
            for i in set(template_ids(t)):
                by_cat[i].append(t)
        negs = [t for t in pool if not [i for i in template_ids(t) if i not in UNLAB]]
        cats_avail = sorted(i for i in by_cat if i not in UNLAB)
        stats = Counter()
        with open(out / f"{split}.jsonl", "w", encoding="utf-8") as f:
            for _ in range(n):
                k = rng.choice([1, 1, 2, 2, 3])
                chosen = []
                if rng.random() < 0.08 and negs:
                    chosen.append(rng.choice(negs))
                else:
                    chosen.append(rng.choice(by_cat[rng.choice(cats_avail)]))
                chosen += [rng.choice(pool) for _ in range(k - 1)]
                text, spans, off = "", [], 0
                for t in chosen:
                    s, sp = render(t, tax_ids, cat_gen, phrases, split, rng)
                    sep = rng.choice([" ", "\n", "\n\n"]) if text else ""
                    text += sep + s
                    off += len(sep)
                    spans += [(x + off, y + off, l) for x, y, l in sp]
                    off += len(s)
                for _, _, l in spans:
                    stats[l] += 1
                f.write(json.dumps({"text": text, "spans": [{"start": x, "end": y, "label": l} for x, y, l in spans]}, ensure_ascii=False) + "\n")
        print(f"\n{split}: {n} documenti -> {out / (split + '.jsonl')}")
        for c in cats:
            print(f"  {c['id']:28s} {stats[c['id']]:6d}")


def cmd_show(a):
    rows = [json.loads(l) for l in open(a.file, encoding="utf-8")]
    random.Random(a.seed).shuffle(rows)
    for r in rows[:a.n]:
        t = r["text"]
        mark = t
        for s in sorted(r["spans"], key=lambda s: -s["start"]):
            mark = mark[:s["start"]] + f"[{t[s['start']:s['end']]}|{s['label']}]" + mark[s["end"]:]
        print(mark, "\n" + "-" * 60)


def cmd_qwen(a):
    tax = yaml.safe_load(open(a.tax, encoding="utf-8"))
    cats = tax["categorie"]
    ids = {c["id"] for c in cats}
    sem = [c["id"] for c in cats if c["gen"].startswith("frase_")]
    struct = [c["id"] for c in cats if not c["gen"].startswith("frase_")]
    rng = random.Random(a.seed)

    def ask(prompt):
        body = {"model": a.model, "temperature": 0.9, "max_tokens": 4000,
                "messages": [{"role": "user", "content": prompt}], "chat_template_kwargs": {"enable_thinking": False}}
        req = urllib.request.Request(a.url.rstrip("/") + "/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            r = json.load(urllib.request.urlopen(req, timeout=600))
        except urllib.error.HTTPError as e:
            sys.exit(f"HTTP {e.code}: {e.read().decode()[:400]}")
        txt = r["choices"][0]["message"]["content"]
        txt = re.sub(r"<think>.*?</think>", "", txt, flags=re.S).strip()
        m = re.search(r"\[.*\]", txt, flags=re.S)
        return json.loads(m.group(0)) if m else []

    regole = (f"REGOLE DI MARCATURA\n"
              f"1) Dati strutturati: usa SOLO segnaposto tra graffe scelti da: {', '.join('{'+i+'}' for i in struct)}. "
              f"Per ripetere la stessa entita' nella stessa frase usa {{PERSONA#1}}. Non scrivere mai nomi, codici, importi o indirizzi veri.\n"
              f"1b) RETRIBUZIONE e REDDITO_PATRIMONIO solo per importi di una PERSONA FISICA nominata nella stessa frase con {{PERSONA}}. Importi di imprese, fatture, F24, imposte e bilanci NON si marcano: usa {{IMPORTO_GENERICO}}. LUOGO_NASCITA solo dopo 'nato a'. Una frase sensibile riferita a una persona va SEMPRE marcata.\n"
              f"2) Dati semantici: scrivi tu il testo e marcalo cosi': <<ID|testo>>, con ID scelto da: {', '.join(sem)}. "
              f"Lo span deve essere la parte MINIMA che rivela il dato (es. <<SALUTE|terapia oncologica>>, non l'intera frase).\n"
              f"3) Marca OGNI dato sensibile del passaggio, anche di altre categorie. Quello che non e' sensibile (enti pubblici, norme, aliquote, CCNL, date di scadenza, importi di legge) resta in chiaro, senza marcatura.\n"
              f"4) Ogni passaggio: 1-3 frasi, italiano realistico da documento di studio, diverso dagli altri.\n"
              f"Rispondi SOLO con un array JSON di stringhe.")
    out, n_ok, n_bad = open(a.out, "a", encoding="utf-8"), 0, 0
    only = set(a.only.split(",")) if a.only else None
    if only and not only <= ids:
        sys.exit(f"categorie sconosciute in --only: {sorted(only - ids)}")
    jobs = [(c, False) for c in cats if not only or c["id"] in only for _ in range(a.rounds)] + [(None, True)] * a.neg_rounds
    prompts = []
    for c, neg in jobs:
        tipi = ", ".join(rng.sample(DOC_TIPI, 3))
        reg = rng.choice(REGISTRI)
        if neg:
            prompt = (f"Sei un esperto di studi di commercialisti e consulenti del lavoro italiani. Scrivi {a.n} passaggi realistici (1-3 frasi) tratti da: {tipi}; registro {reg}. "
                      f"I passaggi devono contenere SOLO informazioni NON sensibili: enti pubblici (Agenzia delle Entrate, INPS, tribunali), norme e articoli, aliquote, codici tributo, CCNL, scadenze, importi di legge, nozioni generali "
                      f"(malattia, sindacato, licenziamento, legge 104 come norma). Nessun nome di persona, nessun codice, nessuna marcatura; per importi di imprese, fatture, F24 e imposte usa {{IMPORTO_GENERICO}}; per citta' che NON sono luogo di nascita o residenza di una persona (sede, ufficio, riunione) usa {{COMUNE_GENERICO}}; per date di scadenze, riunioni, assunzioni usa {{DATA_GENERICA}}. Rispondi SOLO con un array JSON di stringhe.")
            prompts.append(("NEG", True, prompt))
        else:
            es_si = "; ".join(c.get("esempi_si", [])[:6])
            es_no = "; ".join(c.get("esempi_no", [])[:4])
            prompt = (f"Sei un esperto di studi di commercialisti e consulenti del lavoro italiani. Scrivi {a.n} passaggi realistici tratti da: {tipi}; registro {reg}, "
                      f"in cui compare la categoria {c['id']}: {c['definizione']}\nEsempi che rientrano: {es_si}\nEsempi che NON rientrano (non marcare): {es_no}\n\n{regole}")
            prompts.append((c["id"], False, prompt))

    from concurrent.futures import ThreadPoolExecutor, as_completed
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = {ex.submit(ask, p): (label, neg) for label, neg, p in prompts}
        for fu in as_completed(futs):
            label, neg = futs[fu]
            try:
                items = fu.result()
            except Exception as e:
                print(f"[{label}] errore: {e}", file=sys.stderr)
                continue
            for t in items:
                if not isinstance(t, str):
                    continue
                try:
                    tid = [i for i in template_ids(t) if i not in UNLAB]
                    rest = TAG_RE.sub("", t)
                    good = all(i in ids for i in tid) and (not tid if neg else bool(tid)) and "{" not in rest and "<<" not in rest
                except Exception:
                    good = False
                if good:
                    out.write(json.dumps({"cat": label, "text": t}, ensure_ascii=False) + "\n")
                    n_ok += 1
                else:
                    n_bad += 1
            out.flush()
            print(f"[{label}] totale ok {n_ok}, scartati {n_bad}")


def cmd_audit(a):
    """Seconda lettura: Qwen verifica ogni template con le definizioni della tassonomia.
    Boccia i template con span marcati non pertinenti o con dati sensibili NON marcati."""
    tax = yaml.safe_load(open(a.tax, encoding="utf-8"))
    ids = {c["id"] for c in tax["categorie"]}
    defs = "\n".join(f"- {c['id']}: {c['definizione']} NON rientra: {'; '.join(c.get('esempi_no', [])[:3])}" for c in tax["categorie"])
    rows = [json.loads(l) for l in open(a.templates, encoding="utf-8")]
    done = {}
    if Path(a.out).exists():
        for l in open(a.out, encoding="utf-8"):
            r = json.loads(l)
            done[r["text"]] = r
    todo = [r for r in rows if r["text"] not in done]
    print(f"{len(rows)} template, {len(todo)} da verificare")

    def ask(batch):
        lista = "\n".join(f"[{i}] {r['text']}" for i, r in enumerate(batch))
        prompt = (f"Sei un revisore di annotazioni per un sistema che oscura dati sensibili in documenti di studi di commercialisti e consulenti del lavoro.\n"
                  f"CATEGORIE:\n{defs}\n\n"
                  f"Notazione: {{CATEGORIA}} = valore segnaposto di quella categoria; <<CATEGORIA|testo>> = testo marcato come quella categoria. "
                  f"{{IMPORTO_GENERICO}}, {{COMUNE_GENERICO}}, {{DATA_GENERICA}} sono valori volutamente NON sensibili.\n\n"
                  f"Per ogni passaggio decidi ok=false se: (a) un testo marcato <<..>> non appartiene davvero a quella categoria secondo la definizione; "
                  f"oppure (b) nel testo c'e' un dato sensibile riferito a una persona o impresa specifica (di qualunque categoria) che NON e' marcato ne' e' un segnaposto. "
                  f"Nozioni generali, norme, enti pubblici, aliquote, CCNL non sono dati sensibili. Se dubiti, ok=true.\n\n"
                  f"PASSAGGI:\n{lista}\n\n"
                  f"Rispondi SOLO con un array JSON, un oggetto per passaggio: {{\"i\": numero, \"ok\": true|false, \"problema\": \"breve, solo se ok=false\"}}")
        body = {"model": a.model, "temperature": 0, "max_tokens": 2500,
                "messages": [{"role": "user", "content": prompt}], "chat_template_kwargs": {"enable_thinking": False}}
        req = urllib.request.Request(a.url.rstrip("/") + "/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
        txt = json.load(urllib.request.urlopen(req, timeout=900))["choices"][0]["message"]["content"]
        txt = re.sub(r"<think>.*?</think>", "", txt, flags=re.S)
        m = re.search(r"\[.*\]", txt, flags=re.S)
        try:
            return {int(x["i"]): x for x in json.loads(m.group(0))} if m else {}
        except Exception:  # JSON rotto (virgolette nel testo): recupera solo i e ok
            return {int(i): {"ok": ok == "true", "problema": "(JSON non valido, esito recuperato)"}
                    for i, ok in re.findall(r'"i"\s*:\s*(\d+)\s*,\s*"ok"\s*:\s*(true|false)', txt)}

    from concurrent.futures import ThreadPoolExecutor, as_completed
    batches = [todo[i:i + a.batch] for i in range(0, len(todo), a.batch)]
    n_bad = n_all = 0
    with ThreadPoolExecutor(max_workers=a.workers) as ex, open(a.out, "a", encoding="utf-8") as out:
        futs = {ex.submit(ask, b): b for b in batches}
        for fu in as_completed(futs):
            b = futs[fu]
            try:
                res = fu.result()
            except Exception as e:
                print("errore batch:", e, file=sys.stderr)
                continue
            for i, r in enumerate(b):
                x = res.get(i)
                if x is None:
                    continue
                ok = bool(x.get("ok", True))
                n_all += 1
                n_bad += (not ok)
                out.write(json.dumps({"text": r["text"], "ok": ok, "problema": x.get("problema", "")}, ensure_ascii=False) + "\n")
            out.flush()
            print(f"verificati {n_all}, bocciati {n_bad} ({n_bad / max(n_all, 1):.0%})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    b = sp.add_parser("build")
    b.add_argument("--tax", required=True)
    b.add_argument("--out", default="data")
    b.add_argument("--qwen", help="templates_qwen.jsonl")
    b.add_argument("--no-seed", action="store_true")
    b.add_argument("--audit", help="audit.jsonl prodotto dal comando audit")
    b.add_argument("--n-train", type=int, default=8000)
    b.add_argument("--n-eval", type=int, default=800)
    b.add_argument("--seed", type=int, default=7)
    q = sp.add_parser("qwen")
    q.add_argument("--tax", required=True)
    q.add_argument("--url", default="http://localhost:28002/v1")
    q.add_argument("--model", default="Qwen/Qwen3.8-27B-FP8")
    q.add_argument("--out", default="data/templates_qwen.jsonl")
    q.add_argument("--n", type=int, default=15, help="passaggi per richiesta")
    q.add_argument("--rounds", type=int, default=4, help="richieste per categoria")
    q.add_argument("--neg-rounds", type=int, default=8)
    q.add_argument("--only", default="", help="solo queste categorie, separate da virgola (es. SALUTE,INVALIDITA_DISABILITA)")
    q.add_argument("--seed", type=int, default=1)
    q.add_argument("--workers", type=int, default=8, help="richieste parallele (vLLM le raggruppa)")
    u = sp.add_parser("audit")
    u.add_argument("--tax", required=True)
    u.add_argument("--templates", default="data/templates_qwen.jsonl")
    u.add_argument("--out", default="data/audit.jsonl")
    u.add_argument("--url", default="http://localhost:28002/v1")
    u.add_argument("--model", default="Qwen/Qwen3.8-27B-FP8")
    u.add_argument("--batch", type=int, default=8)
    u.add_argument("--workers", type=int, default=8)
    s = sp.add_parser("show")
    s.add_argument("file")
    s.add_argument("-n", type=int, default=8)
    s.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    {"build": cmd_build, "qwen": cmd_qwen, "show": cmd_show, "audit": cmd_audit}[a.cmd](a)
