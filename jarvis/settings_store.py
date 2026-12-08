"""Čtení a zápis základního nastavení (config.yaml + .env) pro okno Nastavení.

config.yaml se upravuje po řádcích, aby zůstaly komentáře; po úpravě se ověří, že jde načíst
a hodnoty sedí – jinak se nic nezapíše."""
from __future__ import annotations

import os
import re

import yaml

from .config import ROOT

CONFIG = ROOT / "config.yaml"
ENV = ROOT / ".env"
KEYS = ("GEMINI_API_KEY", "OPENAI_API_KEY")
GMAIL = ("GMAIL_ADDRESS", "GMAIL_APP_PASSWORD")


def _q(value: str) -> str:
    """Bezpečný YAML řetězec v uvozovkách."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _set(lines: list[str], section: str | None, key: str, value: str) -> bool:
    """Přepíše hodnotu klíče (top-level, nebo o 2 mezery odsazený v sekci); komentář na řádku zůstane."""
    cur = None
    pat = re.compile(r"^(?P<k>%s%s:)(?P<v>[ \t]*(?:\"(?:[^\"\\]|\\.)*\"|'[^']*'|[^#\n]*?))(?P<c>[ \t]+#.*)?$"
                     % ("  " if section else "", re.escape(key)))
    for i, line in enumerate(lines):
        top = re.match(r"^([A-Za-z_]\w*):", line)
        if top:
            cur = top.group(1)
        if (section is None and top and top.group(1) == key) or (section and cur == section):
            m = pat.match(line)
            if m:
                if not value and not m.group("v").strip():
                    return True                        # prázdné zůstává prázdné (i s odsazením komentáře)
                lines[i] = f"{m.group('k')} {value}".rstrip() + (m.group("c") or "")
                return True
    if section:                                   # klíč v sekci chybí → přidat hned pod hlavičku
        for i, line in enumerate(lines):
            if re.match(r"^%s:\s*(#.*)?$" % re.escape(section), line):
                lines.insert(i + 1, f"  {key}: {value}".rstrip())
                return True
    return False


def read_env() -> dict:
    out = {}
    try:
        for line in ENV.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return out


def current() -> dict:
    cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}
    env = read_env()
    return {
        "user_name": cfg.get("user_name") or "",
        "signature": cfg.get("signature") or "",
        "location": cfg.get("location") or "",
        "client": (cfg.get("email") or {}).get("client", "classic"),
        "provider": (cfg.get("email") or {}).get("provider", "outlook"),
        "gmail_address": env.get("GMAIL_ADDRESS") or "",
        "has_gmail_password": bool(env.get("GMAIL_APP_PASSWORD")),
        "ha_url": env.get("HA_URL") or "",
        "has_ha_token": bool(env.get("HA_TOKEN")),
        "mic_threshold": (cfg.get("voice") or {}).get("mic_threshold"),
        "has_key": {k: bool(env.get(k) or os.getenv(k)) for k in KEYS},
    }


def needs_setup() -> bool:
    """První spuštění: chybí oba klíče (Gemini i OpenAI)."""
    return not any(current()["has_key"].values())


def save(values: dict) -> None:
    """values: user_name, signature, location, client, mic_threshold (None = automaticky),
    keys: {NÁZEV: nový klíč} – prázdné se nemění. Při chybě vyhodí výjimku a nic nezapíše."""
    text = CONFIG.read_text(encoding="utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    _set(lines, None, "user_name", _q(values["user_name"].strip()))
    _set(lines, None, "signature", _q(values["signature"].strip()))
    _set(lines, None, "location", _q(values["location"].strip()))
    _set(lines, "email", "client", values["client"])
    _set(lines, "email", "provider", values.get("provider", "outlook"))
    mt = values.get("mic_threshold")
    _set(lines, "voice", "mic_threshold", "" if mt is None else f"{float(mt):g}")
    new_text = newline.join(lines) + newline
    check = yaml.safe_load(new_text)
    ok = (check.get("user_name") == values["user_name"].strip()
          and check.get("location") == values["location"].strip()
          and (check.get("email") or {}).get("client") == values["client"]
          and (check.get("email") or {}).get("provider", "outlook") == values.get("provider", "outlook")
          and (check.get("voice") or {}).get("mic_threshold") == mt)
    if not ok:
        raise ValueError("Nastavení se nepodařilo bezpečně zapsat do config.yaml – soubor zůstal beze změny.")

    keys = {k: v.strip().strip('"').strip("'") for k, v in (values.get("keys") or {}).items() if v and v.strip()}
    env_lines = ENV.read_text(encoding="utf-8").splitlines() if ENV.exists() else []
    for k, v in keys.items():
        if any(c in v for c in "\r\n "):
            raise ValueError(f"Klíč {k} obsahuje mezeru nebo nový řádek – zkontroluj, co jsi vložil.")
        for i, line in enumerate(env_lines):
            if re.match(r"^\s*%s\s*=" % k, line):
                env_lines[i] = f"{k}={v}"
                break
        else:
            env_lines.append(f"{k}={v}")

    CONFIG.write_text(new_text, encoding="utf-8", newline="")
    if keys:
        ENV.write_text("\n".join(env_lines) + "\n", encoding="utf-8")
