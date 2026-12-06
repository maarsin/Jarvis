"""Připomínky: uložení na disk a hlídání času na pozadí."""
from __future__ import annotations

import datetime as dt
import json
import queue
import threading
import time
import uuid

from .config import ROOT

DATA = ROOT / "data"
FILE = DATA / "reminders.json"


class ReminderStore:
    def __init__(self):
        self.lock = threading.Lock()
        self.due: "queue.Queue[dict]" = queue.Queue()   # připomínky, které je třeba říct
        self.items: list[dict] = self._load()
        self._thread: threading.Thread | None = None

    # ---------- uložení ----------
    def _load(self) -> list[dict]:
        if FILE.exists():
            try:
                return json.loads(FILE.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return []
        return []

    def _save(self) -> None:
        DATA.mkdir(exist_ok=True)
        FILE.write_text(json.dumps(self.items, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---------- operace ----------
    def add(self, text: str, when: dt.datetime) -> dict:
        item = {"id": uuid.uuid4().hex[:6], "text": text, "when": when.isoformat(timespec="seconds")}
        with self.lock:
            self.items.append(item)
            self.items.sort(key=lambda i: i["when"])
            self._save()
        return item

    def remove(self, rid: str) -> dict | None:
        with self.lock:
            for i in self.items:
                if i["id"] == rid:
                    self.items.remove(i)
                    self._save()
                    return i
        return None

    def upcoming(self) -> list[dict]:
        with self.lock:
            return list(self.items)

    def today(self) -> list[dict]:
        d = dt.date.today().isoformat()
        return [i for i in self.upcoming() if i["when"].startswith(d)]

    # ---------- hlídání ----------
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while True:
            now = dt.datetime.now().isoformat(timespec="seconds")
            with self.lock:
                fired = [i for i in self.items if i["when"] <= now]
                if fired:
                    self.items = [i for i in self.items if i not in fired]
                    self._save()
            for i in fired:
                self.due.put(i)
            time.sleep(5)


STORE = ReminderStore()


def parse_when(at: str | None = None, in_minutes: float | None = None) -> dt.datetime:
    """'15:30' (dnes, příp. zítra), '2026-12-01T09:00', nebo za X minut."""
    now = dt.datetime.now()
    if in_minutes is not None:
        return now + dt.timedelta(minutes=float(in_minutes))
    if not at:
        raise ValueError("Zadej čas (at) nebo počet minut (in_minutes).")
    at = at.strip()
    try:
        t = dt.datetime.strptime(at, "%H:%M").time()
        when = dt.datetime.combine(now.date(), t)
        return when if when > now else when + dt.timedelta(days=1)
    except ValueError:
        return dt.datetime.fromisoformat(at)
