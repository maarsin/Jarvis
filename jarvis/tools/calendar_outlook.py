"""Kalendář z Outlooku (hlavní kalendář + podkalendáře: Narozeniny, České svátky…)."""
from __future__ import annotations

import datetime as dt

from . import tool

DAYS = ["po", "út", "st", "čt", "pá", "so", "ne"]
DRY_RUN = False   # testy: událost připraví, ale neuloží
CAL_FOLDER = 9  # olFolderCalendar


def _ns():
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    return win32com.client.Dispatch("Outlook.Application").GetNamespace("MAPI")


def _calendars(ns) -> list:
    main = ns.GetDefaultFolder(CAL_FOLDER)
    out, stack = [], [main]
    while stack:
        f = stack.pop()
        out.append(f)
        stack.extend(list(f.Folders))
    return out


def _naive(t) -> dt.datetime:
    return dt.datetime(t.year, t.month, t.day, t.hour, t.minute)


def events_between(start: dt.datetime, end: dt.datetime) -> list[dict]:
    ns = _ns()
    found = []
    for cal in _calendars(ns):
        items = cal.Items
        items.IncludeRecurrences = True
        items.Sort("[Start]")
        # Outlook filtruje podle místního formátu data (český systém = d.m.rrrr)
        q = f"[Start] < '{end:%d.%m.%Y %H:%M}' AND [End] > '{start:%d.%m.%Y %H:%M}'"
        coll = items.Restrict(q)
        a = coll.GetFirst()
        n = 0
        while a is not None and n < 300:
            n += 1
            s, e = _naive(a.Start), _naive(a.End)
            if s < end and e > start:                   # pojistka, kdyby filtr pochopil datum jinak
                found.append({
                    "nazev": a.Subject,
                    "kalendar": cal.Name,
                    "celodenni": bool(a.AllDayEvent),
                    "zacatek": s,
                    "konec": e,
                    "misto": a.Location or "",
                })
            a = coll.GetNext()
    found.sort(key=lambda x: (x["zacatek"], not x["celodenni"]))
    return found


def _fmt(ev: dict) -> dict:
    s = ev["zacatek"]
    when = f"{DAYS[s.weekday()]} {s:%d.%m.}" + ("" if ev["celodenni"] else f" {s:%H:%M}")
    out = {"kdy": when, "nazev": ev["nazev"], "kalendar": ev["kalendar"]}
    if ev["celodenni"]:
        out["celodenni"] = True
    if ev["misto"]:
        out["misto"] = ev["misto"]
    return out


@tool("Vypíše události z kalendáře (schůzky, narozeniny, svátky) na zadaný počet dní dopředu. "
      "days=1 jen dnes, 7 = týden. offset_days posune začátek (1 = od zítřka).",
      {"days": {"type": "integer", "optional": True},
       "offset_days": {"type": "integer", "optional": True}})
def get_calendar(days: int = 7, offset_days: int = 0) -> dict:
    start = dt.datetime.combine(dt.date.today() + dt.timedelta(days=int(offset_days)), dt.time())
    end = start + dt.timedelta(days=max(1, min(int(days), 60)))
    evs = [_fmt(e) for e in events_between(start, end)]
    return {"od": f"{start:%d.%m.}", "do": f"{end - dt.timedelta(days=1):%d.%m.}", "udalosti": evs}


@tool("Zapíše novou událost do kalendáře. start = 'YYYY-MM-DDTHH:MM' (nebo 'YYYY-MM-DD' pro celý den).",
      {"nazev": {"type": "string"},
       "start": {"type": "string"},
       "delka_minut": {"type": "integer", "description": "výchozí 60", "optional": True},
       "celodenni": {"type": "boolean", "optional": True},
       "pripomenout_minut_predem": {"type": "integer", "description": "výchozí 15 (celodenní: 9:00 den předem)",
                                    "optional": True},
       "misto": {"type": "string", "optional": True}})
def add_calendar_event(nazev: str, start: str, delka_minut: int = 60, celodenni: bool = False,
                       pripomenout_minut_predem: int | None = None, misto: str | None = None) -> str:
    ns = _ns()
    when = dt.datetime.fromisoformat(start)
    if len(start) <= 10:
        celodenni = True
    appt = ns.GetDefaultFolder(CAL_FOLDER).Items.Add(1)  # olAppointmentItem
    appt.Subject = nazev
    # Text v místním formátu – datetime objekt by pywin32 posunul o časové pásmo
    appt.Start = when.strftime("%d.%m.%Y %H:%M") if not celodenni else when.strftime("%d.%m.%Y 00:00")
    if celodenni:
        appt.AllDayEvent = True
    else:
        appt.Duration = int(delka_minut)
    if misto:
        appt.Location = misto
    appt.ReminderSet = True
    appt.ReminderMinutesBeforeStart = (pripomenout_minut_predem if pripomenout_minut_predem is not None
                                       else (15 * 60 if celodenni else 15))
    if DRY_RUN:                       # pro testy: nic neukládat
        info = (appt.Subject, _naive(appt.Start), _naive(appt.End), appt.AllDayEvent)
        appt.Close(1)                 # olDiscard
        return f"[test] {info}"
    appt.Save()
    s = f"{DAYS[when.weekday()]} {when:%d.%m.%Y}" + ("" if celodenni else f" {when:%H:%M}")
    return f"Zapsáno do kalendáře: {nazev} – {s}"
