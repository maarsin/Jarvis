"""Jarvisova dlouhodobá paměť – fakta o uživateli uložená v data/memory.json."""
from __future__ import annotations

import datetime as dt
import json
import threading
import uuid

from .config import ROOT

FILE = ROOT / "data" / "memory.json"
MAX_IN_PROMPT = 150   # kolik nejnovějších faktů dostane mozek do zadání


class MemoryStore:
    def __init__(self):
        self.lock = threading.Lock()
        self.items: list[dict] = self._load()

    def _load(self) -> list[dict]:
        try:
            return json.loads(FILE.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return []

    def _save(self) -> None:
        FILE.parent.mkdir(exist_ok=True)
        FILE.write_text(json.dumps(self.items, ensure_ascii=False, indent=2), encoding="utf-8")

    def add(self, text: str) -> dict:
        text = text.strip()
        with self.lock:
            for i in self.items:                      # stejný fakt neukládej dvakrát
                if i["text"].lower() == text.lower():
                    return i
            item = {"id": uuid.uuid4().hex[:5], "text": text,
                    "date": dt.date.today().isoformat()}
            self.items.append(item)
            self._save()
        return item

    def remove(self, mid: str) -> dict | None:
        with self.lock:
            for i in self.items:
                if i["id"] == mid:
                    self.items.remove(i)
                    self._save()
                    return i
        return None

    def all(self) -> list[dict]:
        with self.lock:
            return list(self.items)

    def prompt_block(self) -> str:
        items = self.all()[-MAX_IN_PROMPT:]
        if not items:
            return "Tvoje dlouhodobá paměť je zatím prázdná."
        lines = "\n".join(f"- [{i['id']}] {i['text']} ({i['date']})" for i in items)
        return f"Co si pamatuješ o uživateli (tvoje dlouhodobá paměť, [id] pro forget):\n{lines}"


MEMORY = MemoryStore()

# ---------- nedávné výsledky agenta (přežijí restart) ----------
AGENT_FILE = ROOT / "data" / "agent_results.json"
AGENT_KEEP = 5


def save_agent_result(task: str, result: str, links: list[dict]) -> None:
    try:
        items = json.loads(AGENT_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        items = []
    items.append({"kdy": dt.datetime.now().strftime("%d.%m. %H:%M"), "ukol": task, "vysledek": result,
                  "odkazy": [{"nazev": l.get("nazev"), "url": l.get("url"), "cena": l.get("cena")}
                             for l in links]})
    AGENT_FILE.parent.mkdir(exist_ok=True)
    AGENT_FILE.write_text(json.dumps(items[-AGENT_KEEP:], ensure_ascii=False, indent=2), encoding="utf-8")


def agent_block() -> str:
    try:
        items = json.loads(AGENT_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return ""
    if not items:
        return ""
    lines = []
    for i in items[-AGENT_KEEP:]:
        links = "; ".join(f"{l['nazev']} ({l.get('cena') or '?'}) {l['url']}" for l in i.get("odkazy", []))
        lines.append(f"- {i['kdy']} úkol: {i['ukol']} → {i['vysledek'][:400]}" + (f" | odkazy: {links}" if links else ""))
    return "Nedávné výsledky agenta (pamatuješ si je i po restartu):\n" + "\n".join(lines)
