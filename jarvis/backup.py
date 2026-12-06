"""Automatická záloha Jarvise (kód, nastavení, paměť, připomínky) do ZIPu.

Nezálohuje: .venv a models (dají se znovu nainstalovat/stáhnout), logy a .env (API klíče do cloudu nepatří).
"""
from __future__ import annotations

import datetime as dt
import os
import zipfile
from pathlib import Path

from .config import ROOT

SKIP_DIRS = {".venv", "models", "__pycache__", ".git"}
SKIP_FILES = {".env", "jarvis.pid", "jarvis.log", "jarvis.old.log"}


def target_dir(cfg: dict) -> Path:
    d = (cfg.get("backup") or {}).get("dir")
    if d:
        return Path(os.path.expandvars(d))
    base = os.getenv("OneDrive") or str(Path.home() / "Documents")
    return Path(base) / "JARVIS-zaloha"


def make_backup(cfg: dict) -> Path:
    out_dir = target_dir(cfg)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"jarvis-{dt.datetime.now():%Y-%m-%d_%H%M}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for root, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for f in files:
                if f in SKIP_FILES or f.endswith(".pyc"):
                    continue
                p = Path(root) / f
                z.write(p, p.relative_to(ROOT))
    keep = int((cfg.get("backup") or {}).get("keep", 14))
    old = sorted(out_dir.glob("jarvis-*.zip"))[:-keep]
    for f in old:
        f.unlink(missing_ok=True)
    return out


def last_backup(cfg: dict) -> dt.datetime | None:
    files = sorted(target_dir(cfg).glob("jarvis-*.zip"))
    return dt.datetime.fromtimestamp(files[-1].stat().st_mtime) if files else None


def run_if_due(cfg: dict) -> Path | None:
    """Záloha, pokud poslední je starší než den (volá se při startu Jarvise)."""
    if not (cfg.get("backup") or {}).get("enabled", False):
        return None
    last = last_backup(cfg)
    if last and dt.datetime.now() - last < dt.timedelta(hours=24):
        return None
    return make_backup(cfg)
