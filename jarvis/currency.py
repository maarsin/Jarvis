"""Kurz eura z ČNB (denní kurzovní lístek, zdarma, bez klíče)."""
from __future__ import annotations

import datetime as dt

import httpx

URL = ("https://www.cnb.cz/cs/financni-trhy/devizovy-trh/kurzy-devizoveho-trhu/"
       "kurzy-devizoveho-trhu/denni_kurz.txt")


def _fetch(day: dt.date | None = None, code: str = "EUR") -> tuple[dt.date, float]:
    params = {"date": day.strftime("%d.%m.%Y")} if day else None
    r = httpx.get(URL, params=params, timeout=10)
    r.raise_for_status()
    lines = r.text.splitlines()
    date = dt.datetime.strptime(lines[0].split(" ")[0], "%d.%m.%Y").date()
    for line in lines[2:]:
        p = line.split("|")
        if len(p) == 5 and p[3] == code:
            return date, float(p[4].replace(",", ".")) / int(p[2])
    raise ValueError(f"{code} v kurzovním lístku není")


def eur_czk() -> dict:
    """{'kurz': 24.335, 'zmena': -0.04, 'datum': date} – změna proti předchozímu lístku."""
    date, rate = _fetch()
    _, prev = _fetch(date - dt.timedelta(days=1))
    return {"kurz": rate, "zmena": rate - prev, "datum": date}
