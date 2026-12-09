"""Hlas: výběr STT (řeč -> text) a TTS (text -> řeč) podle config.yaml."""
from __future__ import annotations

from ..config import api_key, provider_settings


def create_stt(cfg: dict):
    from . import stt
    name, s = provider_settings(cfg, "stt")
    lang = cfg.get("language", "cs")
    if name == "whisper_local":
        return stt.WhisperLocalSTT(s.get("model", "large-v3-turbo"), s.get("device", "cuda"), lang)
    if name == "openai":
        return stt.OpenAISTT(s.get("model", "gpt-4o-transcribe"), api_key(s), lang)
    raise SystemExit(f"[stt] Neznámý provider '{name}'.")


def create_refine_stt(cfg: dict):
    """Přesný přepis vět určených Jarvisovi (volitelný)."""
    from . import stt

    name = (cfg.get("stt") or {}).get("refine")
    if not name:
        return None
    s = dict(cfg["stt"]["providers"].get(name) or {})
    if name == "openai":
        return stt.OpenAISTT(s.get("model", "gpt-4o-transcribe"), api_key(s), cfg.get("language", "cs"))
    if name == "whisper_local":
        return stt.WhisperLocalSTT(s.get("model", "large-v3"), s.get("device", "cuda"), cfg.get("language", "cs"))
    raise SystemExit(f"[stt] Neznámý refine provider '{name}'.")


def _build_tts(name: str, s: dict):
    from . import tts
    if name == "piper":
        return tts.PiperTTS(s.get("voice", "cs_CZ-jirka-medium"))
    if name == "xtts":
        return tts.XTTS(s.get("speaker", "Damien Black"), s.get("speaker_wav", tts.XTTS.DEFAULT_WAV),
                        s.get("language", "cs"), float(s.get("temperature", 0.3)))
    if name == "edge":
        return tts.EdgeTTS(s.get("voice", "cs-CZ-AntoninNeural"))
    if name == "windows":
        return tts.WindowsTTS()
    if name == "openai":
        model = s.get("model", "gpt-realtime-2.1-mini")
        cls = tts.RealtimeTTS if model.startswith("gpt-realtime") else tts.OpenAITTS  # gpt-4o-mini-tts končí 6. 1. 2027
        return cls(model, s.get("voice", "cedar"), api_key(s), s.get("instructions"))
    if name == "gemini":
        return tts.GeminiTTS(s.get("model", "gemini-3.8-flash-lite-tts"), s.get("voice", "Charon"), api_key(s))
    if name == "elevenlabs":
        return tts.ElevenLabsTTS(s["voice_id"], api_key(s), s.get("model", "eleven_multilingual_v2"))
    raise ValueError(f"[tts] Neznámý provider '{name}'.")


def voice_profiles(cfg: dict, family: str | None = None) -> dict:
    allp = (cfg.get("tts") or {}).get("profiles") or {}
    return {k: v for k, v in allp.items() if family is None or v.get("family") in (family, "all")}


def current_family(cfg: dict) -> str:
    """Čí hlasy teď platí: podle rodiny aktivního režimu (GPT → openai, Gemini → gemini)."""
    from ..brains import CURRENT, _state, profiles
    allp = profiles(cfg)
    name = CURRENT.get("profile")
    if name not in allp:                    # při startu ještě mozek nevybral → uložený nebo výchozí režim
        name = _state().get("brain_profile")
        if name not in allp:
            name = (cfg.get("brain") or {}).get("default_profile")
    return (allp.get(name or "") or {}).get("family", "openai")


def voice_for_family(cfg: dict, family: str) -> str | None:
    """Uložený (nebo výchozí) hlas dané rodiny."""
    from ..brains import _state
    avail = voice_profiles(cfg, family)
    wanted = _state().get(f"voice_{family}") or ((cfg.get("tts") or {}).get("default_voice") or {}).get(family)
    return wanted if wanted in avail else next(iter(avail), None)


def live_voice(cfg: dict, family: str, default: str) -> str:
    """Jméno hlasu pro Realtime/Gemini Live – stejné jako v řádku HLAS."""
    prof = voice_profiles(cfg, family).get(voice_for_family(cfg, family) or "")
    if (prof or {}).get("provider") != family:      # místní hlas (Jirka) Live režim neumí
        return default
    return prof.get("voice", default)


def _tts_for_profile(cfg: dict, profile: str | None):
    from . import tts
    try:
        engine = _raw_tts_for_profile(cfg, profile)
    except (SystemExit, RuntimeError) as e:             # např. chybí klíč OpenAI → mluví Edge Antonín
        print(f"[tts] Hlas {profile} nejde ({e}) – mluví Antonín.")
        engine = tts.EdgeTTS("cs-CZ-AntoninNeural")
    if isinstance(engine, (tts.WindowsTTS, tts.PiperTTS)):   # místní hlasy zálohu nepotřebují
        return engine
    return tts.SafeTTS(engine)


def _raw_tts_for_profile(cfg: dict, profile: str | None):
    if profile and profile in voice_profiles(cfg):
        p = dict(voice_profiles(cfg)[profile])
        prov = p.pop("provider", cfg["tts"]["provider"])
        s = dict(cfg["tts"]["providers"].get(prov) or {})
        s.update(p)
        return _build_tts(prov, s)
    name, s = provider_settings(cfg, "tts")
    return _build_tts(name, s)


class TTSProxy:
    """Hlas, který jde přepnout za běhu – zbytek Jarvise drží pořád stejný objekt."""

    def __init__(self, cfg: dict, profile: str | None):
        self.cfg = cfg
        self.profile = profile
        self.engine = _tts_for_profile(cfg, profile)

    @property
    def name(self) -> str:
        return f"{self.engine.name}:{self.profile}" if self.profile else self.engine.name

    def speak(self, text: str, interrupt_hotkey: str | None = None) -> bool:
        return self.engine.speak(text, interrupt_hotkey)

    def synth(self, text: str):
        return self.engine.synth(text)

    def switch(self, profile: str) -> str:
        family = current_family(self.cfg)
        avail = voice_profiles(self.cfg, family)
        if profile not in avail:
            raise LookupError(f"Hlas '{profile}' v tomhle režimu není. Dostupné: {', '.join(avail)}")
        self.engine = _tts_for_profile(self.cfg, profile)   # při chybě (např. chybí klíč) zůstane starý
        self.profile = profile
        from ..brains import _save_state
        from .. import events
        _save_state(**{f"voice_{family}": profile})
        events.emit("voice", name=profile)
        return voice_profiles(self.cfg)[profile].get("label", profile)

    def follow_mode(self) -> None:
        """Po změně režimu přepne na hlas jeho rodiny (GPT ↔ Gemini)."""
        wanted = voice_for_family(self.cfg, current_family(self.cfg))
        if wanted and wanted != self.profile:
            try:
                self.engine = _tts_for_profile(self.cfg, wanted)
                self.profile = wanted
            except Exception as e:  # noqa: BLE001
                print(f"[tts] hlas {wanted} nejde: {e}")
        from .. import events
        events.emit("voice", name=self.profile)


CURRENT_VOICE: dict = {"proxy": None}


def create_tts(cfg: dict):
    proxy = TTSProxy(cfg, voice_for_family(cfg, current_family(cfg)))
    CURRENT_VOICE["proxy"] = proxy
    return proxy
