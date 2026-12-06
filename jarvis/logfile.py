"""Zrcadlí výstup Jarvise do data/jarvis.log (bez barev), aby šel číst i zpětně."""
from __future__ import annotations

import datetime as dt
import re
import sys

from .config import ROOT

LOG = ROOT / "data" / "jarvis.log"
MAX_BYTES = 2_000_000
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


class _Tee:
    def __init__(self, stream, file):
        self.stream, self.file = stream, file
        self._line_start = True

    def write(self, s):
        if self.stream is not None:       # pythonw (HUD bez konzole) nemá stdout
            try:
                self.stream.write(s)
            except Exception:  # noqa: BLE001
                pass
        clean = _ANSI.sub("", s).replace("\r", "")
        if clean:
            if self._line_start:
                clean = f"[{dt.datetime.now():%H:%M:%S}] " + clean
            clean = re.sub(r"\n(?=.)", lambda m: f"\n[{dt.datetime.now():%H:%M:%S}] ", clean)
            self._line_start = clean.endswith("\n")
            self.file.write(clean)
            self.file.flush()
        return len(s)

    def flush(self):
        if self.stream is not None:
            self.stream.flush()
        self.file.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


def start() -> None:
    LOG.parent.mkdir(exist_ok=True)
    if LOG.exists() and LOG.stat().st_size > MAX_BYTES:       # jednoduchá rotace
        LOG.replace(LOG.with_suffix(".old.log"))
    f = open(LOG, "a", encoding="utf-8")
    f.write(f"\n===== Start {dt.datetime.now():%Y-%m-%d %H:%M:%S} =====\n")
    sys.stdout = _Tee(sys.stdout, f)
    sys.stderr = _Tee(sys.stderr, f)
