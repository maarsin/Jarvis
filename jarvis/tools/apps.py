"""Spouštění a zavírání aplikací, otevírání webu."""
from __future__ import annotations

import difflib
import json
import os
import subprocess
import urllib.parse
import webbrowser

import psutil

from . import tool

# Rychlé zkratky pro vestavěné věci Windows
ALIASES = {
    "poznámkový blok": "notepad", "notepad": "notepad",
    "kalkulačka": "calc", "kalkulacka": "calc", "calculator": "calc",
    "průzkumník": "explorer", "pruzkumnik": "explorer", "explorer": "explorer",
    "správce úloh": "taskmgr", "task manager": "taskmgr",
    "nastavení": "ms-settings:", "settings": "ms-settings:",
    "terminál": "wt", "terminal": "wt", "powershell": "powershell", "cmd": "cmd",
    "paint": "mspaint",
    "edge": "msedge", "microsoft edge": "msedge", "msedge": "msedge",
    "chrome": "chrome", "google chrome": "chrome",
}

_start_apps: list[dict] | None = None


def _get_start_apps() -> list[dict]:
    """Seznam všech aplikací ze Startu (klasické i Store aplikace)."""
    global _start_apps
    if _start_apps is None:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
             "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        ).stdout or ""
        data = json.loads(out) if out.strip() else []
        _start_apps = data if isinstance(data, list) else [data]
    return _start_apps


def _find_app(name: str) -> dict | None:
    apps = _get_start_apps()
    low = name.lower()
    exact = [a for a in apps if a["Name"].lower() == low]
    if exact:
        return exact[0]
    contains = [a for a in apps if low in a["Name"].lower()]
    if contains:
        return min(contains, key=lambda a: len(a["Name"]))
    names = [a["Name"] for a in apps]
    close = difflib.get_close_matches(name, names, n=1, cutoff=0.6)
    return next((a for a in apps if a["Name"] == close[0]), None) if close else None


@tool("Spustí aplikaci podle názvu (např. Spotify, Chrome, kalkulačka, Word).",
      {"name": {"type": "string", "description": "Název aplikace"}})
def open_app(name: str) -> str:
    from . import windows_ctl as w

    before = {h for h, _ in w._windows()}
    target = ALIASES.get(name.lower().strip())
    if target:
        os.startfile(target)
        shown = name
    else:
        app = _find_app(name)
        if not app:
            raise LookupError(f"Aplikaci '{name}' jsem v nabídce Start nenašel.")
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app['AppID']}"])
        shown = app["Name"]
    # počkat na okno aplikace a přepnout se do něj (ať další klávesy jdou tam, ne do Jarvise)
    title = w.wait_and_focus(shown, before, timeout=12)
    return f"Spuštěno a aktivní: {title}" if title else f"Spuštěno: {shown} (okno se zatím neukázalo)"


@tool("Zavře běžící aplikaci (ukončí její procesy). Neuložená práce se může ztratit.",
      {"name": {"type": "string", "description": "Název procesu/aplikace, např. 'spotify' nebo 'chrome'"}},
      dangerous=True)
def close_app(name: str) -> str:
    low = name.lower().removesuffix(".exe")
    killed = set()
    for p in psutil.process_iter(["name"]):
        pname = (p.info["name"] or "").lower()
        if pname.removesuffix(".exe") == low or (len(low) >= 4 and low in pname):
            try:
                p.terminate()
                killed.add(p.info["name"])
            except psutil.Error:
                pass
    if not killed:
        raise LookupError(f"Nenašel jsem běžící proces '{name}'.")
    return f"Ukončeno: {', '.join(sorted(killed))}"


@tool("Otevře webovou adresu ve výchozím prohlížeči.",
      {"url": {"type": "string", "description": "URL, např. https://youtube.com"}})
def open_url(url: str) -> str:
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    webbrowser.open(url)
    return f"Otevřeno: {url}"


@tool("OTEVŘE vyhledávání na Googlu nebo YouTube v prohlížeči, ať se uživatel podívá sám. Jen když řekne "
      "'vyhledej', 'hledej na Googlu', 'ukaž mi výsledky'. Když chce ODPOVĚĎ ('najdi mi nejlevnější…', "
      "'zjisti…', 'co je nejlepší…', 'porovnej…'), použij delegate_to_agent.",
      {"query": {"type": "string"},
       "site": {"type": "string", "enum": ["google", "youtube"], "optional": True}})
def web_search(query: str, site: str = "google") -> str:
    q = urllib.parse.quote_plus(query)
    url = (f"https://www.youtube.com/results?search_query={q}" if site == "youtube"
           else f"https://www.google.com/search?q={q}")
    webbrowser.open(url)
    return f"Hledám '{query}' na {site}."
