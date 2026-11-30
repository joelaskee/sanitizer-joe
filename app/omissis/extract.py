"""Estrazione del testo da file. Solo libreria standard, con strumenti di sistema opzionali (pdftotext, tesseract, libreoffice)."""
import email, email.policy, re, shutil, subprocess, tempfile, zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


class ExtractError(Exception):
    pass


def _decode(b):
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            pass
    return b.decode("utf-8", "replace")


def _run(cmd, timeout=120, inp=None):
    return subprocess.run(cmd, capture_output=True, timeout=timeout, input=inp)


# ------------------------------------------------------------- DOCX
def _par_text(p):
    out = []
    for el in p.iter():
        if el.tag == W + "t":
            out.append(el.text or "")
        elif el.tag == W + "tab":
            out.append("\t")
        elif el.tag in (W + "br", W + "cr"):
            out.append("\n")
    return "".join(out)


def _walk(node, lines):
    for ch in node:
        if ch.tag == W + "p":
            lines.append(_par_text(ch))
        elif ch.tag == W + "tbl":
            for tr in ch.iter(W + "tr"):
                cells = []
                for tc in tr.findall(W + "tc"):
                    sub = []
                    _walk(tc, sub)
                    cells.append(" ".join(x for x in sub if x.strip()))
                lines.append(" | ".join(cells))
            lines.append("")
        elif ch.tag in (W + "sdt", W + "sdtContent", W + "body"):
            _walk(ch, lines)


def read_docx(path):
    lines = []
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        order = ["word/document.xml"] + sorted(n for n in names if re.match(r"word/(header|footer|footnotes|endnotes|comments)\d*\.xml$", n))
        for n in order:
            if n not in names:
                continue
            root = ET.fromstring(z.read(n))
            part = []
            _walk(root.find(W + "body") if root.find(W + "body") is not None else root, part)
            if n != "word/document.xml" and any(x.strip() for x in part):
                lines.append(f"[{n.split('/')[-1].split('.')[0]}]")
            lines += part
    return "\n".join(lines)


# ------------------------------------------------------------- XLSX
def _col(ref):
    n = 0
    for c in re.match(r"[A-Z]+", ref).group():
        n = n * 26 + ord(c) - 64
    return n - 1


def read_xlsx(path):
    out = []
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        shared = []
        if "xl/sharedStrings.xml" in names:
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(S + "si"):
                shared.append("".join(t.text or "" for t in si.iter(S + "t")))
        sheets = []
        if "xl/workbook.xml" in names:
            wb = ET.fromstring(z.read("xl/workbook.xml"))
            rels = {}
            if "xl/_rels/workbook.xml.rels" in names:
                for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")):
                    rels[r.get("Id")] = r.get("Target")
            rid = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
            for sh in wb.iter(S + "sheet"):
                t = rels.get(sh.get(rid), "")
                t = t.lstrip("/")
                sheets.append((sh.get("name"), t if t.startswith("xl/") else "xl/" + t))
        if not sheets:
            sheets = [(n, n) for n in sorted(names) if re.match(r"xl/worksheets/sheet\d+\.xml$", n)]
        for name, part in sheets:
            if part not in names:
                continue
            out.append(f"[Foglio: {name}]")
            for row in ET.fromstring(z.read(part)).iter(S + "row"):
                cells = {}
                for c in row.findall(S + "c"):
                    t = c.get("t")
                    v = c.find(S + "v")
                    if t == "s" and v is not None and v.text is not None:
                        val = shared[int(v.text)]
                    elif t == "inlineStr":
                        val = "".join(x.text or "" for x in c.iter(S + "t"))
                    else:
                        val = v.text if v is not None and v.text is not None else ""
                    if val != "":
                        cells[_col(c.get("r"))] = val
                if cells:
                    out.append("\t".join(cells.get(i, "") for i in range(max(cells) + 1)))
    return "\n".join(out)


# ------------------------------------------------------------- PDF e immagini
def ocr_available():
    return bool(shutil.which("tesseract"))


def _ocr_image(path):
    r = _run(["tesseract", str(path), "-", "-l", "ita+eng"], 180)
    if r.returncode != 0:
        r = _run(["tesseract", str(path), "-"], 180)
    return _decode(r.stdout)


def read_pdf(path):
    text = ""
    if shutil.which("pdftotext"):
        r = _run(["pdftotext", "-layout", str(path), "-"], 120)
        text = _decode(r.stdout)
    else:
        try:
            from pypdf import PdfReader
            text = "\n".join((p.extract_text() or "") for p in PdfReader(str(path)).pages)
        except ImportError:
            raise ExtractError("Per i PDF serve pdftotext (apt install poppler-utils) oppure il pacchetto pypdf.")
    if len(re.sub(r"\s", "", text)) < 40:
        if shutil.which("pdftoppm") and ocr_available():
            with tempfile.TemporaryDirectory() as d:
                _run(["pdftoppm", "-r", "200", "-png", str(path), f"{d}/p"], 300)
                pages = sorted(Path(d).glob("p*.png"))
                text = "\n\n".join(_ocr_image(p) for p in pages)
            if len(re.sub(r"\s", "", text)) < 40:
                raise ExtractError("PDF scansionato: anche l'OCR non ha trovato testo leggibile.")
            return text
        raise ExtractError("Il PDF sembra una scansione senza testo. Installa l'OCR: sudo apt install tesseract-ocr tesseract-ocr-ita")
    return text


def read_image(path):
    if not ocr_available():
        raise ExtractError("Per le immagini serve l'OCR: sudo apt install tesseract-ocr tesseract-ocr-ita")
    return _ocr_image(path)


# ------------------------------------------------------------- altri
def read_eml(path):
    msg = email.message_from_bytes(Path(path).read_bytes(), policy=email.policy.default)
    head = [f"{h}: {msg[h]}" for h in ("From", "To", "Cc", "Subject", "Date") if msg[h]]
    body = msg.get_body(preferencelist=("plain", "html"))
    txt = body.get_content() if body else ""
    if body is not None and body.get_content_type() == "text/html":
        txt = re.sub(r"<[^>]+>", " ", txt)
    return "\n".join(head) + "\n\n" + txt


def _convert(path, target):
    lo = shutil.which("libreoffice") or shutil.which("soffice")
    if not lo:
        raise ExtractError(f"Formato vecchio: serve LibreOffice per convertirlo in .{target}.")
    with tempfile.TemporaryDirectory() as d:
        _run([lo, "--headless", "--convert-to", target, "--outdir", d, str(path)], 180)
        out = next(Path(d).glob(f"*.{target}"), None)
        if not out:
            raise ExtractError("Conversione con LibreOffice non riuscita.")
        return (read_docx if target == "docx" else read_xlsx)(out)


def extract(path, name=None):
    p = Path(path)
    ext = (Path(name).suffix if name else p.suffix).lower()
    if ext == ".docx":
        return read_docx(p)
    if ext in (".xlsx", ".xlsm"):
        return read_xlsx(p)
    if ext == ".pdf":
        return read_pdf(p)
    if ext in (".png", ".jpg", ".jpeg", ".tif", ".tiff"):
        return read_image(p)
    if ext == ".eml":
        return read_eml(p)
    if ext in (".doc", ".rtf", ".odt"):
        return _convert(p, "docx")
    if ext in (".xls", ".ods"):
        return _convert(p, "xlsx")
    if ext in (".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".html", ".htm", ""):
        return _decode(p.read_bytes())
    raise ExtractError(f"Formato non supportato: {ext}")
