"""Test hledání aplikací (spusť z kořene projektu: python scripts/test_apps.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")
from jarvis.tools import apps  # noqa: E402

print("aplikací ve Startu:", len(apps._get_start_apps()))
for n in ["Microsoft Edge", "kalkulačka", "Word", "nastavení"]:
    a = apps._find_app(n)
    print(f"  {n} -> {a and a['Name']}")
