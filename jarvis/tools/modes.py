"""Přepínání režimů mozku hlasem."""
from __future__ import annotations

from . import tool


@tool("Přepne režim (mozek) Jarvise: 'gpt', 'gpt-live', 'gpt-live-plus' (GPT Live plus – plný model, "
      "nejlidštější hlas), 'gemini', 'gemini-live'. Hlas se přepne s ním. "
      "Bez parametru vypíše dostupné režimy a ten aktuální.",
      {"profile": {"type": "string", "description": "název režimu bez diakritiky", "optional": True}})
def switch_mode(profile: str | None = None) -> dict | str:
    from ..brains import CURRENT, apply_profile, profiles

    brain, cfg = CURRENT["brain"], CURRENT["cfg"]
    if brain is None:
        raise RuntimeError("Mozek ještě neběží.")
    avail = profiles(cfg)
    if not profile:
        return {"aktualni": CURRENT.get("profile"), "dostupne": list(avail)}
    from ..voice.listener import normalize
    key = normalize(profile).replace(" ", "-")          # "Gemini Live" -> "gemini-live"
    key = {"dzipiti": "gpt", "realtime": "gpt-live", "gpt-realtime": "gpt-live", "dzemini": "gemini",
           "dzemini-live": "gemini-live", "dzipiti-live": "gpt-live",
           "gpt-live+": "gpt-live-plus", "dzipiti-live-plus": "gpt-live-plus",
           "gpt-live-plas": "gpt-live-plus"}.get(key, key)
    return "Přepnuto na režim " + apply_profile(brain, cfg, key)


@tool("Vypne nebo zapne MIKROFON (poslouchání). Vypnutý = Jarvis neslyší vůbec nic, dokud ho uživatel "
      "nezapne tlačítkem v HUD, Ctrl+M nebo napsaným příkazem. Po vypnutí uživateli řekni, jak ho zapne.",
      {"zapnout": {"type": "boolean", "description": "true = zapnout, false = vypnout"}})
def microphone(zapnout: bool) -> str:
    from .. import events
    events.set_mic(not zapnout)
    return "Mikrofon zapnut – poslouchám." if zapnout else \
        "Mikrofon vypnut. Zapneš ho tlačítkem v HUD, klávesou Ctrl+M nebo napsáním 'zapni mikrofon'."


@tool("Přepne HLAS Jarvise (jak zní). V režimech GPT: cedar, ash (muži), marin, coral (ženy). V režimech "
      "Gemini: charon, puck (muži), kore, aoede (ženy). Nezaměňovat s režimem mozku (switch_mode). "
      "Bez parametru vypíše hlasy aktuálního režimu.",
      {"voice": {"type": "string", "description": "název hlasu bez diakritiky", "optional": True}})
def switch_voice(voice: str | None = None) -> dict | str:
    from ..voice import CURRENT_VOICE, current_family, voice_profiles
    from ..voice.listener import normalize

    proxy = CURRENT_VOICE["proxy"]
    if proxy is None:
        raise RuntimeError("Hlas běží jen v hlasovém režimu.")
    avail = voice_profiles(proxy.cfg, current_family(proxy.cfg))
    if not voice:
        return {"aktualni": proxy.profile, "dostupne": list(avail)}
    key = normalize(voice).replace(" ", "")
    # "Kore", "Charona", "Marinu" – stačí začátek jména
    match = next((n for n in avail if key.startswith(n[:3]) or n.startswith(key[:3])), key)
    if match not in avail and match in voice_profiles(proxy.cfg):
        return ("Tenhle hlas patří k jinému režimu. Hlasy jsou podle režimu: GPT má cedar, ash, marin, "
                "coral; Gemini má charon, puck, kore, aoede.")
    return "Hlas přepnut na " + proxy.switch(match)
