"""Výběr mozku podle config.yaml + přepínání režimů (profilů) za běhu."""
from __future__ import annotations

import json

from openai import OpenAI

from ..config import ROOT, api_key, provider_settings
from ..tools import ConfirmFn
from .openai_compat import OpenAICompatBrain

STATE = ROOT / "data" / "state.json"
CURRENT: dict = {"brain": None, "cfg": None, "profile": None, "engine": "brain"}


def _state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_state(**kw) -> None:
    s = _state()
    s.update(kw)
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")


def profiles(cfg: dict) -> dict:
    return (cfg.get("brain") or {}).get("profiles") or {}


def _resolve(cfg: dict, profile: dict) -> tuple[str, dict]:
    """Profil -> (provider, nastavení) – doplní adresu/klíč z brain.providers."""
    prov = profile.get("provider", cfg["brain"]["provider"])
    settings = dict(cfg["brain"]["providers"].get(prov) or {})
    settings.pop("reasoning_effort", None)   # přemýšlení určuje jen profil (ne všechny modely ho umí)
    settings.update({k: v for k, v in profile.items() if k != "provider"})
    return prov, settings


def apply_profile(brain: OpenAICompatBrain, cfg: dict, name: str, remember: bool = True) -> str:
    prof = profiles(cfg).get(name)
    if prof is None:
        raise LookupError(f"Režim '{name}' neexistuje. Dostupné: {', '.join(profiles(cfg))}")
    from .. import events
    if prof.get("engine") in ("realtime", "gemini_live"):   # hlasové modely – mozek zůstává jako záloha
        CURRENT.update(profile=name, engine=prof["engine"])
        if remember:
            _save_state(brain_profile=name)
        events.emit("mode", name=name)
        _follow_voice()
        return prof.get("label", name)
    CURRENT["engine"] = "brain"
    prov, s = _resolve(cfg, prof)
    if prov != brain.provider or s.get("base_url") != getattr(brain, "base_url", None):
        brain.client = OpenAI(api_key=api_key(s) or "not-needed", base_url=s.get("base_url"))
        brain.base_url = s.get("base_url")
    brain.provider, brain.model = prov, s["model"]
    brain.extra = {"reasoning_effort": s["reasoning_effort"]} if s.get("reasoning_effort") else {}
    CURRENT["profile"] = name
    if remember:
        _save_state(brain_profile=name)
    events.emit("mode", name=name)
    _follow_voice()
    return prof.get("label", name)


def _follow_voice() -> None:
    """Režim určuje rodinu hlasů – hlas se přepne s ním (GPT ↔ Gemini)."""
    from ..voice import CURRENT_VOICE
    if CURRENT_VOICE.get("proxy") is not None:
        CURRENT_VOICE["proxy"].follow_mode()


def create_brain(cfg: dict, system_prompt: str, confirm: ConfirmFn):
    name, settings = provider_settings(cfg, "brain")
    # openai, ollama, gemini i claude mluví formátem OpenAI Chat Completions,
    # liší se jen adresou, klíčem a modelem.
    brain = OpenAICompatBrain(
        provider=name,
        model=settings["model"],
        api_key=api_key(settings) or "not-needed",
        base_url=settings.get("base_url"),
        system_prompt=system_prompt,
        confirm=confirm,
        max_tool_steps=cfg["brain"].get("max_tool_steps", 8),
    )
    brain.base_url = settings.get("base_url")
    if settings.get("reasoning_effort"):
        brain.extra["reasoning_effort"] = settings["reasoning_effort"]
    CURRENT.update(brain=brain, cfg=cfg)
    # poslední zvolený režim (nebo výchozí)
    wanted = _state().get("brain_profile")
    if wanted not in profiles(cfg):                     # starý/zrušený režim → výchozí
        wanted = cfg["brain"].get("default_profile")
    if wanted and wanted in profiles(cfg):
        apply_profile(brain, cfg, wanted, remember=False)
    return brain
