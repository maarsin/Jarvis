"""Jarvisův vlastní adresář (data/contacts.json): jméno → e-mail.

Nový Outlook si kontakty drží v cloudu a klasický Outlook (přes který Jarvis hledá) je nevidí,
proto si Jarvis pamatuje adresy sám.
"""
from __future__ import annotations

import json
import unicodedata

from .config import ROOT

FILE = ROOT / "data" / "contacts.json"


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(c for c in s if not unicodedata.combining(c)).strip()


# české pády křestních jmen → 1. pád ("Karlovi" → "karel")
_ENDINGS = ("ovi", "em", "ou", "e", "u", "i", "a")


def _forms(word: str) -> set[str]:
    w = norm(word)
    out = {w}
    for end in _ENDINGS:
        if w.endswith(end) and len(w) - len(end) >= 3:
            stem = w[: -len(end)]
            out |= {stem, stem + "a"}
            if stem.endswith("l"):          # Karl-ovi → Karel, Pavl-ovi → Pavel
                out.add(stem[:-1] + "el")
    return out


def load() -> dict[str, str]:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save(name: str, email: str) -> None:
    data = load()
    data[name.strip()] = email.strip()
    FILE.parent.mkdir(exist_ok=True)
    FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def matches(query: str, name: str) -> bool:
    """'Karel', 'Karlovi', 'Karel Novák' i 'Novákovi' najde 'Karel Novák'."""
    parts = set(norm(name).split())
    q = query.split()
    return bool(q) and all(_forms(w) & parts for w in q)


def find(query: str) -> list[tuple[str, str]]:
    return [(n, e) for n, e in load().items() if matches(query, n)]
