"""Načtení config.yaml a .env."""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
ENV_WARNINGS: list[str] = []          # česká upozornění na špatné řádky v .env (main je ukáže i v HUD)
_ENV_LINE = re.compile(r"^\s*(export\s+)?[A-Za-z_][A-Za-z0-9_]*\s*=\s*\S*\s*(#.*)?$")


def check_env(path: Path) -> list[str]:
    """Najde řádky .env, kterým python-dotenv nerozumí, a vrátí srozumitelná upozornění."""
    out = []
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (FileNotFoundError, UnicodeDecodeError):
        return out
    for n, line in enumerate(lines, 1):
        t = line.strip()
        if not t or t.startswith("#") or _ENV_LINE.match(line):
            continue
        # obsah řádku nevypisujeme – mohl by v něm být klíč (lidi konzoli fotí a sdílejí)
        out.append(f"Soubor .env, řádek {n} je špatně. Má tam být NÁZEV=klíč (bez mezer a uvozovek), "
                   f"poznámka musí začínat znakem #. Nejjednodušší: klíče vlož přes ⚙ Nastavení.")
    return out


def load_config(path: Path | None = None) -> dict:
    env = ROOT / ".env"
    ENV_WARNINGS[:] = check_env(env)
    for w in ENV_WARNINGS:
        print(f"[pozor] {w}")
    logging.getLogger("dotenv.main").setLevel(logging.ERROR)   # anglická varování nahrazují ta česká výše
    load_dotenv(env)
    path = path or ROOT / "config.yaml"
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def provider_settings(cfg: dict, section: str) -> tuple[str, dict]:
    """Vrátí (jméno_providera, jeho_nastavení) pro sekci brain/stt/tts/realtime."""
    sec = cfg[section]
    name = sec["provider"]
    try:
        settings = dict(sec["providers"][name] or {})
    except KeyError:
        raise SystemExit(f"[config] Provider '{name}' není v sekci '{section}.providers'.")
    return name, settings


def api_key(settings: dict) -> str | None:
    env = settings.get("api_key_env")
    if not env:
        return None
    key = os.getenv(env)
    if not key:
        raise SystemExit(f"[config] Chybí API klíč: nastav {env} v souboru .env")
    return key
