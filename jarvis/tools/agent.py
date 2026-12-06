"""Předání složitého úkolu agentovi Claude Code (běží na pozadí, využívá předplatné Claude).

Jarvis zavolá `claude -p "<úkol>"` v neinteraktivním režimu. Agent smí jen nástroje povolené v
config.yaml (agent.allowed_tools) – výchozí je jen čtení a hledání na webu (bezpečné).
Výsledek se vloží do fronty events.agent_results a Jarvis ho ohlásí, až bude hotový.
"""
from __future__ import annotations

import os
import queue
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .. import events
from . import tool

CFG: dict = {}   # main.py nastaví config
RESULTS: "queue.Queue[dict]" = queue.Queue()
_running: dict[int, dict] = {}


def claude_path() -> str | None:
    p = shutil.which("claude")
    if p:
        return p
    for cand in (Path.home() / ".local" / "bin" / "claude.exe",
                 Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "claude" / "claude.exe"):
        if cand.exists():
            return str(cand)
    return None


def _run(job_id: int, task: str) -> None:
    acfg = CFG.get("agent") or {}
    exe = claude_path()
    started = time.time()
    # Podrobné pokyny jsou v pracovní složce agenta: CLAUDE.md + skill nakupni-pruzkum
    prompt = ("Řiď se pokyny v CLAUDE.md (česky, stručně, na konec ---ODKAZY--- s JSONem). "
              "Úkol: " + task)
    cmd = [exe, "-p", prompt, "--output-format", "text"]
    allowed = acfg.get("allowed_tools", "WebSearch,WebFetch,Task,Agent,Skill")
    if allowed:
        cmd += ["--allowedTools", allowed]
    # Bezpečnost: agent nesmí číst soubory (.env s klíči), měnit je ani spouštět příkazy.
    cmd += ["--disallowedTools", "Read,Glob,Grep,Bash,PowerShell,Edit,Write,NotebookEdit"]
    workdir = Path(os.path.expandvars(acfg.get("workdir", str(Path(__file__).resolve().parents[2] / "agent"))))
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=int(acfg.get("timeout_seconds", 600)), cwd=str(workdir),
                           creationflags=0x08000000)
        out = (p.stdout or "").strip() or (p.stderr or "").strip() or "Agent nic nevrátil."
        ok = p.returncode == 0
    except subprocess.TimeoutExpired:
        out, ok = "Agent to nestihl v časovém limitu.", False
    except Exception as e:  # noqa: BLE001
        out, ok = f"Agent selhal: {type(e).__name__}: {e}", False
    _running.pop(job_id, None)
    text, links = split_links(out)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=6) as ex:           # obrázky paralelně, ať to nezdržuje
        files = list(ex.map(lambda l: _download_image(l.get("obrazek") or _og_image(l["url"])), links))
    links = [dict(l, obrazek_soubor=f) for l, f in zip(links, files)]
    RESULTS.put({"task": task, "result": text[:2500], "links": links, "ok": ok,
                 "seconds": time.time() - started})


def split_links(out: str) -> tuple[str, list[dict]]:
    """Oddělí mluvený text od přiloženého JSONu s odkazy."""
    import json
    import re

    if "---ODKAZY---" not in out:
        return out.strip(), []
    text, _, tail = out.partition("---ODKAZY---")
    m = re.search(r"\[.*\]", tail, re.S)
    links = []
    if m:
        try:
            for item in json.loads(m.group(0))[:6]:
                url = str(item.get("url", ""))
                if url.startswith(("http://", "https://")):
                    links.append({"nazev": str(item.get("nazev", url))[:120], "url": url,
                                  "obrazek": str(item.get("obrazek") or ""), "cena": str(item.get("cena") or "")})
        except (json.JSONDecodeError, AttributeError):
            pass
    return text.strip(), links


IMG_DIR = Path(__file__).resolve().parents[2] / "data" / "img_cache"


def _og_image(url: str) -> str | None:
    """Náhledový obrázek stránky (og:image / twitter:image), když agent obrázek nepřiložil."""
    import re
    from urllib.parse import urljoin

    try:
        import httpx

        r = httpx.get(url, timeout=6, follow_redirects=True,
                      headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "cs"})
        head = r.text[:300_000]
        for pat in (r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)',
                    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image',
                    r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)'):
            m = re.search(pat, head, re.I)
            if m:
                return urljoin(str(r.url), m.group(1).replace("&amp;", "&"))
    except Exception:  # noqa: BLE001
        pass
    return None


def _download_image(url: str | None) -> str | None:
    """Stáhne obrázek produktu (max 3 MB, jen obrázky) a zmenší ho do mezipaměti. Vrací cestu nebo None."""
    if not url or not url.startswith(("http://", "https://")):
        return None
    try:
        import hashlib
        import io

        import httpx
        from PIL import Image

        IMG_DIR.mkdir(parents=True, exist_ok=True)
        path = IMG_DIR / (hashlib.sha1(url.encode()).hexdigest()[:16] + ".png")
        if path.exists():
            return str(path)
        r = httpx.get(url, timeout=10, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        if not r.headers.get("content-type", "").startswith("image/") or len(r.content) > 3_000_000:
            return None
        img = Image.open(io.BytesIO(r.content))
        img.thumbnail((160, 160))
        img.convert("RGBA").save(path, "PNG")
        return str(path)
    except Exception:  # noqa: BLE001
        return None


@tool("Předá úkol agentovi Claude Code, který pracuje na pozadí (projde web, čte soubory, řeší problémy "
      "krok za krokem) a vrátí ODPOVĚĎ – např. 'najdi mi nejlevnější mikrofon do 1000 Kč', 'zjisti, proč "
      "nejde tisk', 'porovnej…', 'co je nejlepší…', 'kolik stojí…'. Na běžné věci (aplikace, hudba, "
      "pošta, tabulky…) a na pouhé otevření vyhledávání ('vyhledej na Googlu') ho NEPOUŽÍVEJ. "
      "Hned se vrátí; výsledek Jarvis ohlásí sám, až bude hotový (může trvat i minuty).",
      {"ukol": {"type": "string", "description": "úkol pro agenta, jasně a česky"}},
      dangerous=True)
def delegate_to_agent(ukol: str) -> str:
    if not claude_path():
        raise RuntimeError("Claude Code není nainstalovaný (příkaz 'claude' nenalezen).")
    for j in _running.values():                     # stejný úkol už běží → nespouštět znovu
        if j["task"].strip().lower() == ukol.strip().lower():
            return "Na tomhle úkolu už agent pracuje, ohlásím výsledek, až bude hotový."
    job_id = int(time.time() * 1000)
    _running[job_id] = {"task": ukol, "started": time.time()}
    threading.Thread(target=_run, args=(job_id, ukol), daemon=True).start()
    events.emit("tool", name=f"agent pracuje: {ukol[:50]}", status="…")
    return "Předáno agentovi, pracuje na pozadí. Až bude hotový, ohlásím výsledek."


@tool("Řekne, jestli agent ještě na něčem pracuje a jak dlouho.")
def agent_status() -> dict:
    now = time.time()
    return {"bezi": [{"ukol": j["task"], "sekund": int(now - j["started"])} for j in _running.values()]}
