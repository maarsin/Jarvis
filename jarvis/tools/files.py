"""Uložení textu do souboru (na plochu / do Dokumentů) – spolehlivě a s ověřením."""
from __future__ import annotations

import os
import re
from pathlib import Path

from . import tool


def _folder(name: str) -> Path:
    from win32com.shell import shell, shellcon

    csidl = {"plocha": shellcon.CSIDL_DESKTOPDIRECTORY, "dokumenty": shellcon.CSIDL_PERSONAL}.get(name)
    if csidl is None:
        raise ValueError("Složka musí být 'plocha' nebo 'dokumenty'.")
    return Path(shell.SHGetFolderPath(0, csidl, None, 0))


def _safe_name(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\n\r\t]', "", name).strip(" .") or "Jarvis"
    return name[:80]


# Bezpečnost: otevírá jen dokumenty, obrázky a média – žádné programy ani skripty (.exe, .bat, .ps1…)
SAFE_EXT = {".txt", ".md", ".rtf", ".pdf", ".doc", ".docx", ".odt", ".xls", ".xlsx", ".ods", ".csv",
            ".ppt", ".pptx", ".odp", ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic",
            ".mp3", ".wav", ".flac", ".m4a", ".ogg", ".mp4", ".mkv", ".avi", ".mov", ".wmv"}


def _safe_to_open(p) -> bool:
    """Dokument/médium, nebo zástupce .url na webovou stránku (např. Google Tabulka) – ne na program."""
    ext = p.suffix.lower()
    if ext in SAFE_EXT:
        return True
    if ext == ".url":
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return False
        m = re.search(r"^URL=(.+)$", text, re.M | re.I)
        return bool(m and m.group(1).strip().lower().startswith(("https://", "http://")))
    return False


@tool("Otevře soubor (dokument, obrázek, hudbu, video – ne programy) z plochy nebo dokumentů podle (části) názvu – např. 'otevři tu uloženou básničku'. "
      "Bez přesného názvu otevře naposledy změněný soubor, jehož název obsahuje hledané slovo.",
      {"nazev": {"type": "string", "description": "název nebo jeho část, např. 'básnička'"},
       "slozka": {"type": "string", "enum": ["plocha", "dokumenty"], "optional": True}})
def open_file(nazev: str, slozka: str = "plocha") -> str:
    from .. voice.listener import normalize

    want = normalize(nazev)
    folders = [_folder(slozka)] + [_folder(s) for s in ("plocha", "dokumenty") if s != slozka]
    hits = []
    for folder in folders:
        for p in folder.iterdir():
            if p.is_file() and _safe_to_open(p) and want in normalize(p.stem):
                hits.append(p)
    if not hits:
        raise LookupError(f"Soubor obsahující '{nazev}' jsem na ploše ani v dokumentech nenašel.")
    newest = max(hits, key=lambda p: p.stat().st_mtime)
    os.startfile(newest)
    return f"Otevřeno: {newest.name}"


@tool("Uloží text do NOVÉHO textového souboru na plochu nebo do dokumentů a ověří, že existuje. "
      "Použij na 'ulož to na plochu', 'napiš básničku a ulož ji'. Existující soubor nepřepíše (přidá číslo). "
      "otevrit=true soubor rovnou otevře v Poznámkovém bloku.",
      {"nazev": {"type": "string", "description": "název souboru bez přípony, např. 'Básnička'"},
       "text": {"type": "string"},
       "slozka": {"type": "string", "enum": ["plocha", "dokumenty"], "optional": True},
       "otevrit": {"type": "boolean", "optional": True}})
def save_text_file(nazev: str, text: str, slozka: str = "plocha", otevrit: bool = False) -> str:
    folder = _folder(slozka)
    base = _safe_name(nazev)
    path = folder / f"{base}.txt"
    i = 2
    while path.exists():
        path = folder / f"{base} ({i}).txt"
        i += 1
    path.write_text(text, encoding="utf-8-sig")       # s BOM – Poznámkový blok pozná češtinu
    if not path.exists():
        raise OSError("Soubor se nepodařilo uložit.")
    if otevrit:
        os.startfile(path)
    return f"Uloženo a ověřeno: {path}"
