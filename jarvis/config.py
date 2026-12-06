"""Načtení config.yaml a .env."""
from __future__ import annotations

import os
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


def load_config(path: Path | None = None) -> dict:
    load_dotenv(ROOT / ".env")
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
