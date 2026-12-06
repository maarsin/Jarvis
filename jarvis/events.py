"""Události mezi Jarvisem (hlasová smyčka) a HUD oknem.

Jarvis volá emit("state", value="listening") apod.; HUD se přihlásí přes subscribe().
Opačným směrem: HUD vkládá napsané příkazy do `typed` a odpovědi na potvrzení do `confirm_answer`.
"""
from __future__ import annotations

import queue
import threading
from typing import Callable

_subs: list[Callable[[str, dict], None]] = []

typed: "queue.Queue[str]" = queue.Queue()            # příkazy napsané v HUD
confirm_answer: "queue.Queue[bool]" = queue.Queue()  # klik Ano/Ne v HUD
stop_speaking = threading.Event()                    # tlačítko Přerušit v HUD
mic_muted = threading.Event()                        # vypnutý mikrofon – Jarvis neposlouchá
last_user_text = ""                                  # poslední věta uživatele (pro pojistky nástrojů)
music_until = 0.0                                    # do kdy asi hraje hudba (time.time) – pak jen s oslovením


def set_mic(muted: bool) -> None:
    if muted:
        mic_muted.set()
    else:
        mic_muted.clear()
    emit("mic", muted=muted)


def subscribe(fn: Callable[[str, dict], None]) -> None:
    _subs.append(fn)


def emit(kind: str, **data) -> None:
    for fn in list(_subs):
        try:
            fn(kind, data)
        except Exception:  # noqa: BLE001 – chyba v okně nesmí shodit Jarvise
            pass


def drain(q: queue.Queue) -> None:
    while not q.empty():
        try:
            q.get_nowait()
        except queue.Empty:
            break
