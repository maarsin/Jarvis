"""Nástroje pro připomínky."""
from __future__ import annotations

from ..scheduler import STORE, parse_when
from . import tool


@tool("Nastaví připomínku, kterou Jarvis v daný čas ŘEKNE NAHLAS – použij na každé 'připomeň mi…'. "
      "Zadej buď in_minutes (za kolik minut), nebo at ('HH:MM' pro dnešek/nejbližší, nebo 'YYYY-MM-DDTHH:MM'). "
      "Text připomínky napiš tak, aby dával smysl i zítra (např. i s názvy věcí). "
      "'Každý den/týden/měsíc/rok' → vyplň opakovat (a at = první termín).",
      {"text": {"type": "string", "description": "Co připomenout, např. 'vzít si léky'"},
       "in_minutes": {"type": "number", "optional": True},
       "at": {"type": "string", "optional": True},
       "opakovat": {"type": "string", "enum": ["denně", "týdně", "měsíčně", "ročně"], "optional": True}})
def set_reminder(text: str, in_minutes: float | None = None, at: str | None = None,
                 opakovat: str | None = None) -> dict:
    item = STORE.add(text, parse_when(at, in_minutes), opakovat)
    out = {"nastaveno": item["text"], "kdy": _fmt(item["when"]), "id": item["id"]}
    if item.get("repeat"):
        out["opakovani"] = item["repeat"]
    return out


def _fmt(when: str) -> str:
    return when.replace("T", " ")[:16]


@tool("Vypíše nadcházející připomínky (jen_dnes=true → jen ty s dnešním datem, pro ranní přehled).",
      {"jen_dnes": {"type": "boolean", "optional": True}})
def list_reminders(jen_dnes: bool = False) -> list[dict]:
    items = STORE.today() if jen_dnes else STORE.upcoming()
    return [{"id": i["id"], "text": i["text"], "kdy": _fmt(i["when"]), **({"opakovani": i["repeat"]}
             if i.get("repeat") else {})} for i in items]


@tool("Zruší připomínku podle id (id zjistíš přes list_reminders).",
      {"id": {"type": "string"}})
def cancel_reminder(id: str) -> str:  # noqa: A002
    item = STORE.remove(id)
    if not item:
        raise LookupError(f"Připomínka {id} neexistuje.")
    return f"Zrušeno: {item['text']}"
