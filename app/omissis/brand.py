"""Marchio dell'app: nome, titolo, colore della fascia, logo o sigla. Default SRH; altri marchi in brands/<nome>/."""
import base64, html, json, os
from pathlib import Path

DEFAULT = {"nome": "Omissis", "titolo": "Omissis · sanitizzazione privata e sovrana", "colore": "#1f2a44",
           "logo": "", "sigla": "", "sigla_menu": "Ω"}


def load():
    d = Path(os.environ.get("OMISSIS_BRAND_DIR", Path(__file__).with_name("brand")))
    b = dict(DEFAULT)
    try:
        b.update(json.loads((d / "brand.json").read_text(encoding="utf-8")))
        b["_dir"] = str(d)
    except (OSError, ValueError):
        pass
    return b


def logo_html(b):
    if b.get("logo") and b.get("_dir"):
        try:
            data = base64.b64encode((Path(b["_dir"]) / b["logo"]).read_bytes()).decode()
            return f'<img class="logo" alt="{html.escape(b["nome"])}" src="data:image/png;base64,{data}">'
        except OSError:
            pass
    if b.get("sigla"):
        return f'<span class="sigla">{html.escape(b["sigla"])}</span>'
    return ""


def render(page, b):
    for k, v in {"__NOME__": html.escape(b["nome"]), "__TITOLO__": html.escape(b["titolo"]),
                 "__COLORE__": b["colore"] if b["colore"].startswith("#") and len(b["colore"]) <= 9 else "#1f2a44",
                 "__LOGO__": logo_html(b)}.items():
        page = page.replace(k, v)
    return page
