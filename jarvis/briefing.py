"""Ranní briefing – jednou denně při prvním spuštění, nebo na povel."""
from __future__ import annotations

import datetime as dt
import json

from .config import ROOT
from .voice.listener import normalize

STATE = ROOT / "data" / "state.json"
TRIGGERS = ("briefing", "brifink", "brifing", "ranni briefing", "ranni prehled", "prehled dne", "co je dnes noveho")


def is_trigger(text: str) -> bool:
    n = normalize(text)
    return any(n == t or n.startswith(t + " ") for t in TRIGGERS)


def due_today() -> bool:
    """True, pokud dnes ještě briefing nebyl (a je po 5. hodině ráno)."""
    now = dt.datetime.now()
    if now.hour < 5:
        return False
    try:
        last = json.loads(STATE.read_text(encoding="utf-8")).get("last_briefing")
    except (FileNotFoundError, json.JSONDecodeError):
        last = None
    return last != now.date().isoformat()


def mark_done() -> None:
    STATE.parent.mkdir(exist_ok=True)
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        state = {}
    state["last_briefing"] = dt.date.today().isoformat()
    STATE.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")


def request(user_name: str | None) -> str:
    who = f" (oslovuj ho '{user_name}')" if user_name else ""
    part = "ráno" if dt.datetime.now().hour < 11 else "den"
    from .tools import TOOLS
    mail = (" a nepřečtenou poštu (check_email s unread_only=true): kolik a od koho (max 3 odesílatelé; maily "
            "s hromadny=true jsou reklamy/newslettery – ty jen souhrnně, např. 'a dvě reklamy'; když nic, řekni "
            "to jednou větou)") if "check_email" in TOOLS else " (poštu NEzmiňuj – je vypnutá)"
    return (f"[Automatický pokyn] Udělej krátký přehled dne pro uživatele{who}: pozdrav (je {part}), "
            f"datum a den v týdnu, počasí (get_weather), dnešní kalendář (get_calendar days=1 – hlavně kdo má "
            f"narozeniny nebo svátek a schůzky; když nic, nezmiňuj), dnešní připomínky (list_reminders s jen_dnes=true; když žádné, připomínky vůbec nezmiňuj){mail}. "
            f"Max 6 vět, s tvým typickým humorem a jednou povzbudivou větou na konec.")
