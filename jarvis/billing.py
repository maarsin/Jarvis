"""Útrata za OpenAI z oficiálního Costs API (potřebuje Admin klíč) + odhad zbývajícího kreditu.

OpenAI zůstatek kreditu přes API nesděluje, proto: zůstatek zadaný v config.yaml k datu
(billing.balance_usd, billing.balance_date) minus útrata od toho dne = odhad, kolik zbývá.
Data z Costs API mohou být zpožděná o několik hodin.
"""
from __future__ import annotations

import datetime as dt
import json
import os

import httpx

from .config import ROOT

URL = "https://api.openai.com/v1/organization/costs"


def _admin_key(cfg: dict) -> str:
    env = (cfg.get("billing") or {}).get("admin_key_env", "OPENAI_ADMIN_KEY")
    key = os.getenv(env)
    if not key:
        raise RuntimeError(
            f"Chybí Admin klíč OpenAI ({env} v souboru .env). Vytvoř ho na platform.openai.com → "
            "Settings → Organization → Admin keys (jen pro čtení útraty) a vlož do .env.")
    return key


def costs_since(cfg: dict, since: dt.date) -> list[tuple[dt.date, float]]:
    """Denní útrata v USD od data 'since' (včetně)."""
    key = _admin_key(cfg)
    start = int(dt.datetime.combine(since, dt.time(), tzinfo=dt.timezone.utc).timestamp())
    params: dict = {"start_time": start, "bucket_width": "1d", "limit": 180}
    days: list[tuple[dt.date, float]] = []
    while True:
        r = httpx.get(URL, params=params, headers={"Authorization": f"Bearer {key}"}, timeout=20)
        r.raise_for_status()
        data = r.json()
        for b in data.get("data", []):
            day = dt.datetime.fromtimestamp(b["start_time"], dt.timezone.utc).date()
            total = sum(float((res.get("amount") or {}).get("value") or 0) for res in b.get("results", []))
            days.append((day, total))
        if not data.get("has_more") or not data.get("next_page"):
            break
        params["page"] = data["next_page"]
    return days


STATE = ROOT / "data" / "billing_state.json"


def _offset(balance: float, since: dt.date, spent_now: float) -> float:
    """Útrata, kterou zadaný zůstatek už obsahuje (zaznamená se při prvním výpočtu po změně zůstatku)."""
    key = f"{balance:.2f}@{since.isoformat()}"
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        state = {}
    if state.get("key") != key:
        state = {"key": key, "offset": spent_now, "recorded": dt.datetime.now().isoformat(timespec="minutes")}
        STATE.parent.mkdir(exist_ok=True)
        STATE.write_text(json.dumps(state), encoding="utf-8")
    return float(state["offset"])


def summary(cfg: dict) -> dict:
    b = cfg.get("billing") or {}
    since = b.get("balance_date")
    since = dt.date.fromisoformat(str(since)) if since else dt.date.today().replace(day=1)
    today = dt.datetime.now(dt.timezone.utc).date()
    days = costs_since(cfg, min(since, today))
    spent = sum(v for d, v in days if d >= since)
    out = {
        "utraceno_od": since.isoformat(),
        "utraceno_usd": round(spent, 4),
        "dnes_usd": round(sum(v for d, v in days if d == today), 4),
        "poznamka": "Data OpenAI bývají zpožděná o pár hodin.",
    }
    if b.get("balance_usd") is not None:
        bal = float(b["balance_usd"])
        offset = _offset(bal, since, spent)        # co už zadaný zůstatek zahrnuje
        out["zbyva_odhad_usd"] = round(bal - (spent - offset), 2)
        out["zustatek_zadany_usd"] = bal
    return out
