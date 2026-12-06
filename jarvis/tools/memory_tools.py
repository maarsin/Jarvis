"""Nástroje pro Jarvisovu dlouhodobou paměť."""
from __future__ import annotations

from ..memory import MEMORY
from . import tool


@tool("Uloží do dlouhodobé paměti trvalou informaci o uživateli nebo jeho blízkých "
      "(oblíbené věci, zvyky, lidé, důležité události). Formuluj stručně ve 3. osobě, "
      "např. 'Bratr má rád rum.'",
      {"fact": {"type": "string"}})
def remember(fact: str) -> str:
    item = MEMORY.add(fact)
    return f"Zapamatováno [{item['id']}]: {item['text']}"


@tool("Smaže informaci z dlouhodobé paměti podle id (id vidíš v zadání u každé vzpomínky).",
      {"id": {"type": "string"}})
def forget(id: str) -> str:  # noqa: A002
    item = MEMORY.remove(id)
    if not item:
        raise LookupError(f"Vzpomínka {id} neexistuje.")
    return f"Zapomenuto: {item['text']}"
