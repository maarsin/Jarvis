"""Ruční záloha Jarvise:  .venv\\Scripts\\python.exe scripts\\backup.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis.backup import make_backup  # noqa: E402
from jarvis.config import load_config  # noqa: E402

if __name__ == "__main__":
    print("Záloha uložena:", make_backup(load_config()))
