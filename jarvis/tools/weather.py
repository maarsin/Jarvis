"""Počasí z Open-Meteo (zdarma, bez API klíče)."""
from __future__ import annotations

import httpx

from . import tool

DEFAULT_CITY = "Praha"   # main.py přepíše podle config.yaml (location)

CODES = {0: "jasno", 1: "skoro jasno", 2: "polojasno", 3: "zataženo", 45: "mlha", 48: "mlha s námrazou",
         51: "slabé mrholení", 53: "mrholení", 55: "silné mrholení", 61: "slabý déšť", 63: "déšť",
         65: "silný déšť", 66: "mrznoucí déšť", 67: "silný mrznoucí déšť", 71: "slabé sněžení",
         73: "sněžení", 75: "silné sněžení", 77: "sněhová zrna", 80: "přeháňky", 81: "silné přeháňky",
         82: "prudké přeháňky", 85: "sněhové přeháňky", 86: "silné sněhové přeháňky",
         95: "bouřka", 96: "bouřka s kroupami", 99: "silná bouřka s kroupami"}

_geo_cache: dict[str, tuple[float, float, str]] = {}


def _geocode(city: str) -> tuple[float, float, str]:
    if city not in _geo_cache:
        r = httpx.get("https://geocoding-api.open-meteo.com/v1/search",
                      params={"name": city, "count": 1, "language": "cs"}, timeout=15)
        r.raise_for_status()
        res = (r.json().get("results") or [None])[0]
        if not res:
            raise LookupError(f"Město '{city}' jsem nenašel.")
        _geo_cache[city] = (res["latitude"], res["longitude"], res["name"])
    return _geo_cache[city]


def icon(code: int, is_day: bool = True) -> str:
    """Emoji ikona podle kódu počasí WMO."""
    if code in (0, 1):
        return "☀️" if is_day else "🌙"
    if code == 2:
        return "⛅" if is_day else "☁️"
    if code == 3:
        return "☁️"
    if code in (45, 48):
        return "🌫️"
    if code in (51, 53, 55, 61, 63, 80, 81):
        return "🌦️" if is_day and code in (51, 61, 80) else "🌧️"
    if code in (65, 82, 66, 67):
        return "🌧️"
    if code in (71, 73, 75, 77, 85, 86):
        return "❄️"
    if code in (95, 96, 99):
        return "⛈️"
    return "🌡️"


def hourly(hours: int = 5, city: str | None = None) -> list[dict]:
    """Předpověď na nejbližší hodiny (pro HUD)."""
    lat, lon, _ = _geocode(city or DEFAULT_CITY)
    r = httpx.get("https://api.open-meteo.com/v1/forecast", params={
        "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_hours": hours + 1,
        "hourly": "temperature_2m,precipitation_probability,weather_code,is_day",
    }, timeout=15)
    r.raise_for_status()
    h = r.json()["hourly"]
    out = []
    for i in range(1, min(hours + 1, len(h["time"]))):     # od příští celé hodiny
        out.append({"cas": h["time"][i][11:16], "teplota": h["temperature_2m"][i],
                    "srazky": h["precipitation_probability"][i] or 0,
                    "ikona": icon(h["weather_code"][i], bool(h["is_day"][i]))})
    return out


@tool("Zjistí aktuální počasí a předpověď na dnešek a zítřek.",
      {"city": {"type": "string", "description": "Město; vynech pro domovské", "optional": True}})
def get_weather(city: str | None = None) -> dict:
    lat, lon, name = _geocode(city or DEFAULT_CITY)
    r = httpx.get("https://api.open-meteo.com/v1/forecast", params={
        "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 2,
        "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
    }, timeout=15)
    r.raise_for_status()
    d = r.json()
    cur, day = d["current"], d["daily"]
    return {
        "misto": name,
        "ted": {"teplota": cur["temperature_2m"], "pocitove": cur["apparent_temperature"],
                "stav": CODES.get(cur["weather_code"], "?"), "vitr_kmh": cur["wind_speed_10m"]},
        "dnes": {"max": day["temperature_2m_max"][0], "min": day["temperature_2m_min"][0],
                 "srazky_pravdepodobnost": day["precipitation_probability_max"][0],
                 "stav": CODES.get(day["weather_code"][0], "?")},
        "zitra": {"max": day["temperature_2m_max"][1], "min": day["temperature_2m_min"][1],
                  "srazky_pravdepodobnost": day["precipitation_probability_max"][1],
                  "stav": CODES.get(day["weather_code"][1], "?")},
    }
