"""Soubory a fotky přiložené v HUD (tlačítko PŘILOŽIT, přetažení myší, Ctrl+V obrázku).

Přiložené soubory čekají v PENDING, dokud uživatel nepošle příkaz (napsaný i hlasový).
Pak se přesunou do CURRENT – na ty se Jarvis může ptát i v dalších větách (nástroj read_attachment).
"""
from __future__ import annotations

import base64
import re
import threading
import time
import zipfile
from pathlib import Path

from .config import ROOT

DIR = ROOT / "data" / "attachments"           # sem se ukládají obrázky vložené ze schránky
IMAGE = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
TEXT = {".txt", ".md", ".csv", ".json", ".log", ".py", ".ini", ".yaml", ".yml", ".xml", ".html", ".htm"}
MAX_TEXT = 12000                              # znaků textu, které dostane mozek

_lock = threading.Lock()
PENDING: list[Path] = []
CURRENT: list[Path] = []


def kind(p: Path) -> str:
    s = p.suffix.lower()
    if s in IMAGE:
        return "obrázek"
    if s == ".pdf":
        return "PDF"
    if s == ".docx":
        return "Word"
    if s in TEXT:
        return "text"
    return "soubor"


def add(path: str | Path) -> Path:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Soubor {p} neexistuje.")
    with _lock:
        if p not in PENDING:
            PENDING.append(p)
    return p


def save_clipboard_image(qimage) -> Path:
    DIR.mkdir(parents=True, exist_ok=True)
    p = DIR / f"vlozeny_obrazek_{time.strftime('%Y%m%d_%H%M%S')}_{int(time.time() * 1000) % 1000:03d}.png"
    qimage.save(str(p), "PNG")
    return add(p)


def clear_pending() -> None:
    with _lock:
        PENDING.clear()


def take() -> list[Path]:
    """Při odeslání příkazu: čekající soubory se stanou aktuálními."""
    with _lock:
        if PENDING:
            CURRENT[:] = PENDING
            PENDING.clear()
            return list(CURRENT)
    return []


def note(files: list[Path]) -> str:
    """Poznámka pro mozek, připojená před uživatelovu větu."""
    names = ", ".join(f"{p.name} ({kind(p)})" for p in files)
    return (f"[Uživatel přiložil v okně Jarvise: {names}. Obsah zjistíš nástrojem read_attachment – "
            f"zavolej ho, než o souboru něco řekneš.] ")


# ---------------------------------------------------------------- čtení obsahu
def _docx_text(p: Path) -> str:
    with zipfile.ZipFile(p) as z:
        xml = z.read("word/document.xml").decode("utf-8", "replace")
    xml = re.sub(r"</w:p>", "\n", xml)
    return re.sub(r"<[^>]+>", "", xml)


def _pdf_via_model(p: Path, question: str) -> str:
    """PDF přečte model s viděním (OpenAI umí PDF přímo) – bez instalace dalších knihoven."""
    from . import vision
    client = vision._get_client()
    data = base64.b64encode(p.read_bytes()).decode()
    r = client.chat.completions.create(
        model=vision._settings["model"],
        messages=[{"role": "system", "content": vision.INSTRUCTIONS.replace("snímek obrazovky", "dokument")},
                  {"role": "user", "content": [
                      {"type": "text", "text": question},
                      {"type": "file", "file": {"filename": p.name,
                                                "file_data": f"data:application/pdf;base64,{data}"}}]}],
        **({"reasoning_effort": vision._settings["reasoning_effort"]}
           if vision._settings.get("reasoning_effort") else {}))
    return (r.choices[0].message.content or "").strip()


def read(p: Path, question: str) -> dict:
    k = kind(p)
    if k == "obrázek":
        from PIL import Image

        from . import vision
        with Image.open(p) as img:
            return {"soubor": p.name, "druh": k, "co_vidim": vision.describe(img, question)}
    if k == "PDF":
        if p.stat().st_size > 20 * 1024 * 1024:
            raise ValueError("PDF je větší než 20 MB, to neotevřu.")
        return {"soubor": p.name, "druh": k, "obsah": _pdf_via_model(p, question)}
    if k == "Word":
        text = _docx_text(p)
    elif k == "text":
        text = p.read_text(encoding="utf-8", errors="replace")
    else:
        raise ValueError(f"Soubor typu {p.suffix or 'bez přípony'} neumím otevřít "
                         "(umím obrázky, PDF, Word .docx a textové soubory).")
    cut = len(text) > MAX_TEXT
    return {"soubor": p.name, "druh": k, "text": text[:MAX_TEXT],
            **({"poznamka": f"zkráceno, celkem {len(text)} znaků"} if cut else {})}
