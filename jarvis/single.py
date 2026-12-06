"""Pojistka: Jarvis smí běžet jen jednou (jinak by dva poslouchali a mluvili přes sebe)."""
from __future__ import annotations

import atexit
import os

import psutil

from .config import ROOT

PID_FILE = ROOT / "data" / "jarvis.pid"


def already_running() -> bool:
    try:
        pid = int(PID_FILE.read_text())
    except (FileNotFoundError, ValueError):
        return False
    if pid == os.getpid() or not psutil.pid_exists(pid):
        return False
    try:
        cmd = " ".join(psutil.Process(pid).cmdline())
    except psutil.Error:
        return False
    return "main.py" in cmd


def claim() -> None:
    PID_FILE.parent.mkdir(exist_ok=True)
    PID_FILE.write_text(str(os.getpid()))

    def release():
        try:
            if PID_FILE.read_text() == str(os.getpid()):
                PID_FILE.unlink()
        except OSError:
            pass

    atexit.register(release)
