"""Guard mode – okamžitá podpůrná hláška na spouštěcí frázi (bez AI)."""
from __future__ import annotations

import random

from .voice.listener import normalize


class Guard:
    def __init__(self, cfg: dict | None):
        cfg = cfg or {}
        self.triggers = [normalize(t) for t in cfg.get("triggers", [])]
        self.lines = [" ".join(f"{k}: {v}" for k, v in l.items()) if isinstance(l, dict) else str(l)
                      for l in cfg.get("lines", [])]
        self._last: str | None = None

    def match(self, text: str) -> bool:
        n = normalize(text)
        return bool(self.lines) and any(n == t or n.startswith(t + " ") for t in self.triggers)

    def line(self) -> str:
        choices = [l for l in self.lines if l != self._last] or self.lines
        self._last = random.choice(choices)
        return self._last
