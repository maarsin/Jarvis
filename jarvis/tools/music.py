"""Hudba na přání – spustí video z YouTube; další písnička jde do STEJNÉ záložky (žádné hromadění záložek)."""
from __future__ import annotations

import random
import re
import time
import urllib.parse
import webbrowser

import httpx

from . import tool

# Náhodný výběr – klidně doplň vlastní oblíbené
SOUNDTRACKS = [
    "Hans Zimmer Interstellar soundtrack", "Hans Zimmer Time Inception", "Gladiator Now We Are Free",
    "Pirates of the Caribbean He's a Pirate", "Lord of the Rings Concerning Hobbits", "Hans Zimmer Dune soundtrack",
    "The Dark Knight soundtrack Hans Zimmer", "Ludovico Einaudi Experience", "Howard Shore The Shire",
    "John Williams Jurassic Park theme", "Game of Thrones main theme", "Dexter main title theme",
    "Hans Zimmer Cornfield Chase", "Avengers theme Alan Silvestri", "Harry Potter Hedwig's theme",
    "Two Steps From Hell Heart of Courage", "Star Wars main theme John Williams", "The Last of Us soundtrack",
]
NINETIES = [
    "Haddaway What Is Love", "Dr. Alban It's My Life", "Culture Beat Mr. Vain", "Corona The Rhythm of the Night",
    "2 Unlimited No Limit", "Snap! Rhythm Is a Dancer", "La Bouche Be My Lover", "Ace of Base All That She Wants",
    "Roxette The Look", "Eagle-Eye Cherry Save Tonight", "Bon Jovi It's My Life", "Scooter How Much Is the Fish",
    "Vengaboys Boom Boom Boom Boom", "Backstreet Boys Everybody", "Gala Freed from Desire",
    "Eiffel 65 Blue Da Ba Dee", "Robert Miles Children", "No Doubt Don't Speak",
]
MODERN = [
    "The Weeknd Blinding Lights", "Dua Lipa Levitating", "Imagine Dragons Believer", "Coldplay Viva la Vida",
    "Ed Sheeran Shape of You", "Harry Styles As It Was", "Avicii Wake Me Up", "Calvin Harris Summer",
    "Miley Cyrus Flowers", "OneRepublic Counting Stars", "Bruno Mars Uptown Funk", "David Guetta Titanium",
    "Kygo Firestone", "Linkin Park The Emptiness Machine", "Teddy Swims Lose Control", "Sabrina Carpenter Espresso",
]
RANDOM_POOL = SOUNDTRACKS + NINETIES + MODERN
_played: list[str] = []          # ať se nevrací stejná videa


def _search(query: str) -> list[tuple[str, str]]:
    q = urllib.parse.quote_plus(query)
    r = httpx.get(f"https://www.youtube.com/results?search_query={q}",
                  headers={"Accept-Language": "cs,en;q=0.8", "User-Agent": "Mozilla/5.0"},
                  timeout=15, follow_redirects=True)
    r.raise_for_status()
    out, seen = [], set()
    for m in re.finditer(r'"videoId":"([\w-]{11})".{0,600}?"title":\{"runs":\[\{"text":"(.*?)"\}', r.text, re.S):
        vid, title = m.group(1), m.group(2)
        if vid not in seen:
            seen.add(vid)
            out.append((vid, title))
    if not out:
        out = [(v, query) for v in dict.fromkeys(re.findall(r'"videoId":"([\w-]{11})"', r.text))]
    return out


def _available(vid: str) -> bool:
    """Ověří, že video existuje a jde přehrát (smazaná/soukromá/blokovaná vrací chybu)."""
    try:
        r = httpx.get("https://www.youtube.com/oembed",
                      params={"url": f"https://www.youtube.com/watch?v={vid}", "format": "json"}, timeout=5)
        return r.status_code == 200
    except Exception:  # noqa: BLE001
        return True          # při výpadku kontroly raději zkusit


def _open_in_youtube_tab(url: str) -> bool:
    """Je-li otevřené okno s YouTube, načte video tam (Ctrl+L, adresa, Enter). False = žádné není."""
    import keyboard

    from . import windows_ctl as w

    for hwnd, title in w._windows():
        if "youtube" in title.lower() and any(b in title.lower() for b in w.BROWSERS):
            w.force_foreground(hwnd)
            time.sleep(0.3)
            keyboard.send("ctrl+l")
            time.sleep(0.2)
            w._paste(url)
            keyboard.send("enter")
            return True
    return False


@tool("Pustí hudbu nebo video na YouTube podle přání (interpret, skladba, žánr, nálada). Je-li YouTube už "
      "otevřené, pustí to ve STEJNÉ záložce. 'Jinou písničku' = zavolej znovu s jiným dotazem (ne media_control "
      "next). 'Něco náhodně / random' = nahodne=true (vybere náhodně soundtrack, devadesátky nebo moderní hit podle vkusu uživatele). "
      "Video se spustí samo – NEvolej potom media_control play_pause.",
      {"query": {"type": "string", "description": "např. 'Queen Bohemian Rhapsody'; u nahodne vynech",
                 "optional": True},
       "nahodne": {"type": "boolean", "optional": True}})
def play_music(query: str | None = None, nahodne: bool = False) -> str:
    if nahodne or not query:
        choices = [q for q in RANDOM_POOL if q not in _played[-6:]] or RANDOM_POOL
        query = random.choice(choices)
    results = _search(query)
    if not results:
        webbrowser.open(f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query)}")
        return f"Přímé video jsem nenašel, otevřel jsem vyhledávání '{query}'."
    candidates = [(v, t) for v, t in results[:8] if v not in _played] or results[:8]
    vid, title = next(((v, t) for v, t in candidates if _available(v)), candidates[0])
    _played.append(vid)
    _played.append(query)
    url = f"https://www.youtube.com/watch?v={vid}"
    if not _open_in_youtube_tab(url):
        webbrowser.open(url)
    from .. import events
    events.music_until = time.time() + 15 * 60     # hudba může prosakovat do mikrofonu → jen s oslovením
    return f"Hraje: {title}"
