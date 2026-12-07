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
    "paint": "mspaint",
    "edge": "msedge", "microsoft edge": "msedge", "msedge": "msedge",
    "chrome": "chrome", "google chrome": "chrome",
}

# Lidové/staré názvy → jak se aplikace jmenuje ve Startu
NAME_SYNONYMS = {
    "můj telefon": "Propojení s telefonem", "muj telefon": "Propojení s telefonem",
    "your phone": "Propojení s telefonem", "phone link": "Propojení s telefonem",
    "propojení s telefonem": "Propojení s telefonem", "připojení s telefonem": "Propojení s telefonem",
    "telefon": "Propojení s telefonem",
}

# Bezpečnost: příkazové řádky Jarvis neotevírá (pokyn schovaný v e-mailu/na webu by je mohl zneužít).
SHELL_WORDS = ("powershell", "pwsh", "cmd", "příkazový řádek", "prikazovy radek", "command prompt",
               "terminál", "terminal", "wsl", "bash", "ubuntu", "git bash")


def _is_shell(name: str) -> bool:
    low = name.lower().strip().removesuffix(".exe")
    return low in ("wt", "cmd", "pwsh") or any(w in low for w in SHELL_WORDS if len(w) > 3)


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

    shell_msg = ("Příkazovou řádku, PowerShell ani terminál z bezpečnostních důvodů neotevírám – "
                 "to musí uživatel udělat sám.")
    if _is_shell(name):
        raise PermissionError(shell_msg)
    before = {h for h, _ in w._windows()}
    target = ALIASES.get(name.lower().strip())
    if target:
        os.startfile(target)
        shown = name
    else:
        app = _find_app(NAME_SYNONYMS.get(name.lower().strip(), name))
        if not app:
            raise LookupError(f"Aplikaci '{name}' jsem v nabídce Start nenašel.")
        if _is_shell(app["Name"]) or _is_shell(app["AppID"].split("\\")[-1]):
            raise PermissionError(shell_msg)
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app['AppID']}"])
        shown = app["Name"]
    # počkat na okno aplikace a přepnout se do něj (ať další klávesy jdou tam, ne do Jarvise)
    title = w.wait_and_focus(shown, before, timeout=12)
    return f"Spuštěno a aktivní: {title}" if title else f"Spuštěno: {shown} (okno se zatím neukázalo)"


# Běžné názvy → přesný název procesu (bez .exe)
PROCESS_NAMES = {
    "edge": "msedge", "microsoft edge": "msedge", "chrome": "chrome", "google chrome": "chrome",
    "firefox": "firefox", "word": "winword", "excel": "excel", "powerpoint": "powerpnt",
    "outlook": "olk", "nový outlook": "olk", "klasický outlook": "outlook", "spotify": "spotify",
    "poznámkový blok": "notepad", "kalkulačka": "calculatorapp", "paint": "mspaint",
    "vlc": "vlc", "steam": "steam", "discord": "discord", "teams": "ms-teams", "audacity": "audacity",
}


@tool("Zavře běžící aplikaci (ukončí procesy s PŘESNÝM názvem). Neuložená práce se může ztratit. "
      "name = název aplikace nebo procesu (edge, chrome, word, spotify…).",
      {"name": {"type": "string", "description": "Název procesu/aplikace, např. 'spotify' nebo 'chrome'"}},
      dangerous=True)
def close_app(name: str) -> str:
    low = name.lower().strip().removesuffix(".exe")
    low = PROCESS_NAMES.get(low, low)
    killed = set()
    for p in psutil.process_iter(["name"]):
        pname = (p.info["name"] or "").lower()
        if pname.removesuffix(".exe") == low:           # jen PŘESNÝ název (ne "edge" v msedgewebview2)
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
