"""Rozpoznávání řeči."""
from __future__ import annotations

import glob
import os
import sys

import numpy as np

from ..config import ROOT
from .audio import to_wav_bytes

MODELS_DIR = ROOT / "models"
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")          # stahování přes Xet se zasekávalo

# Žádná nápověda (initial_prompt) – Whisper si ji z ticha/šumu vymýšlí jako skutečnou řeč.
HINT: dict[str, str] = {}

# Fráze, které si přepisové modely známě vymýšlejí z ticha (titulky YouTube apod.)
PHANTOMS = ("titulky", "děkuji za pozornost", "děkuji za sledování", "napište do komentářů",
            "odebírejte", "www.", "otevři edge, zavři prohlížeč", "youtube, hlasitost")


def is_phantom(text: str) -> bool:
    t = text.lower()
    return any(p in t for p in PHANTOMS)

# Přepisy s nízkou jistotou (vzdálená TV, šum) zahodíme
MIN_AVG_LOGPROB = -0.9
MAX_NO_SPEECH = 0.5


def _add_cuda_dll_dirs() -> None:
    """Na Windows zpřístupní CUDA knihovny z balíčků nvidia-* (cuBLAS, cuDNN)."""
    for site in sys.path:
        for bin_dir in glob.glob(os.path.join(site, "nvidia", "*", "bin")):
            os.add_dll_directory(bin_dir)
            os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")


def cuda_available() -> bool:
    """Má počítač grafiku NVIDIA použitelnou pro Whisper? (bez ní nestahovat velký model zbytečně)"""
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:  # noqa: BLE001
        return False


class WhisperLocalSTT:
    """faster-whisper lokálně. Na GPU zkusí CUDA, při chybě spadne na CPU."""

    def __init__(self, model: str, device: str = "cuda", language: str = "cs"):
        from faster_whisper import WhisperModel

        self.language = language
        root = str(MODELS_DIR / "whisper")
        if device == "cuda" and not cuda_available():
            print("[stt] Grafika NVIDIA nenalezena – používám menší model na procesoru.")
            device = "cpu"
        if device == "cuda":
            _add_cuda_dll_dirs()
            try:
                self.model = WhisperModel(model, device="cuda", compute_type="float16", download_root=root)
                self._warmup()
                self.device = "cuda"
                return
            except Exception as e:  # noqa: BLE001
                print(f"[stt] CUDA nejde ({type(e).__name__}: {e}); používám CPU.")
        cpu_model = model if model in ("tiny", "base", "small") else "small"
        self.model = WhisperModel(cpu_model, device="cpu", compute_type="int8", download_root=root)
        self.device = "cpu"

    def _warmup(self) -> None:
        segs, _ = self.model.transcribe(np.zeros(16000, dtype=np.float32), language=self.language)
        list(segs)

    def transcribe(self, audio: np.ndarray) -> str:
        segs, _ = self.model.transcribe(audio, language=self.language, beam_size=5,
                                        vad_filter=False, condition_on_previous_text=False)
        kept, rejected = [], []
        for s in segs:
            ok = s.avg_logprob >= MIN_AVG_LOGPROB and s.no_speech_prob <= MAX_NO_SPEECH
            (kept if ok else rejected).append(s.text.strip())
        self.last_rejected = " ".join(rejected).strip()    # nejisté – listener z nich vyloví "Jarvisi"
        text = " ".join(kept).strip()
        return "" if is_phantom(text) else text


def normalize_level(audio: np.ndarray, target: float = 0.7, max_gain: float = 8.0) -> np.ndarray:
    """Vyrovná hlasitost záznamu před přesným přepisem: tichou řeč zesílí (max 8×), hlasitou nechá.
    Špička se měří bez ojedinělých lupnutí (99,9. percentil)."""
    a = audio.astype(np.float32) - float(np.mean(audio))       # bez stejnosměrné složky
    peak = float(np.percentile(np.abs(a), 99.9)) if a.size else 0.0
    if peak < 1e-4:
        return a
    gain = min(max_gain, max(1.0, target / peak))
    return np.clip(a * gain, -1.0, 1.0)


class OpenAISTT:
    def __init__(self, model: str, key: str, language: str = "cs", prompt: str | None = None):
        from openai import OpenAI

        self.client = OpenAI(api_key=key)
        self.model = model
        self.language = language
        self.prompt = prompt
        self.device = "cloud"

    def transcribe(self, audio: np.ndarray) -> str:
        # záměrně BEZ "prompt" – nápovědu by model z ticha vrátil jako řeč
        r = self.client.audio.transcriptions.create(
            model=self.model, file=("audio.wav", to_wav_bytes(normalize_level(audio))), language=self.language)
        text = r.text.strip()
        return "" if is_phantom(text) else text
