"""Převod textu na řeč. Každý hlas umí synth() -> (samples, sample_rate)."""
from __future__ import annotations

import asyncio
import queue
import re
import threading

import numpy as np

from ..config import ROOT
from .audio import play

MODELS_DIR = ROOT / "models"


def clean_for_speech(text: str) -> str:
    text = re.sub(r"https?://\S+", "odkaz", text)
    text = re.sub(r"[*_#`>|]", "", text)
    return re.sub(r"\s+", " ", text).strip()


class BaseTTS:
    name = "base"

    def synth(self, text: str) -> tuple[np.ndarray, int]:
        raise NotImplementedError

    def speak(self, text: str, interrupt_hotkey: str | None = None) -> bool:
        """Mluví po větách: první větu přehraje hned, další připravuje na pozadí."""
        text = clean_for_speech(text)
        if not text:
            return True
        chunks = split_sentences(text)
        if len(chunks) == 1:
            samples, sr = self.synth(chunks[0])
            return play(samples, sr, interrupt_hotkey)

        q: "queue.Queue" = queue.Queue(maxsize=2)
        stop = threading.Event()

        def producer():
            for c in chunks:
                if stop.is_set():
                    break
                try:
                    q.put(self.synth(c))
                except Exception as e:  # noqa: BLE001
                    q.put(e)
                    break
            q.put(None)

        threading.Thread(target=producer, daemon=True).start()
        while True:
            item = q.get()
            if item is None:
                return True
            if isinstance(item, Exception):
                raise item
            if not play(*item, interrupt_hotkey):
                stop.set()
                return False


def split_sentences(text: str, min_len: int = 25) -> list[str]:
    """Rozdělí text na věty; krátké věty slepí, ať zvuk nezní kouskovaně."""
    parts = re.split(r"(?<=[.!?…])(?<!\d\.)\s+", text)    # „4. prosince“ nerozdělit – tečka za číslem není konec věty
    out: list[str] = []
    for p in parts:
        if out and (len(out[-1]) < min_len or len(p) < 8):
            out[-1] += " " + p
        else:
            out.append(p)
    return [o for o in out if o.strip()]


class PiperTTS(BaseTTS):
    """Lokální hlas zdarma. Model se při prvním použití stáhne do models/piper."""
    name = "piper"
    BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"

    def __init__(self, voice: str):
        from piper import PiperVoice

        path = self._ensure_voice(voice)
        self.voice = PiperVoice.load(str(path))

    def _ensure_voice(self, voice: str):
        import httpx

        lang_region, name, quality = voice.split("-", 2)      # cs_CZ, jirka, medium
        lang = lang_region.split("_")[0]
        d = MODELS_DIR / "piper"
        d.mkdir(parents=True, exist_ok=True)
        onnx = d / f"{voice}.onnx"
        for f in (onnx, d / f"{voice}.onnx.json"):
            if not f.exists():
                url = f"{self.BASE}/{lang}/{lang_region}/{name}/{quality}/{f.name}"
                print(f"[tts] Stahuji {f.name} …")
                with httpx.stream("GET", url, follow_redirects=True, timeout=120) as r:
                    r.raise_for_status()
                    with open(f, "wb") as out:
                        for chunk in r.iter_bytes():
                            out.write(chunk)
        return onnx

    def synth(self, text):
        chunks = list(self.voice.synthesize(text))
        audio = np.concatenate([c.audio_int16_array for c in chunks])
        return audio, chunks[0].sample_rate


class XTTS(BaseTTS):
    """Místní hlas XTTS v2 (Coqui) na grafice – zdarma, bez internetu, licence CPML jen nekomerčně.
    Model v models/xtts. Hlas = vestavěný mluvčí (speaker) nebo napodobený z nahrávky (speaker_wav)."""
    name = "xtts"
    _model = None                       # jeden model pro všechny hlasy (zabírá ~2 GB VRAM)
    _lock = threading.Lock()

    DEFAULT_WAV = "data/voices/antonin_vzor.wav"     # česká vzorová nahrávka → lepší výslovnost

    def __init__(self, speaker: str = "Damien Black", speaker_wav: str | None = DEFAULT_WAV,
                 language: str = "cs", temperature: float = 0.3):
        self.language = language
        self.speaker = speaker
        self.temperature = temperature
        wav = ROOT / speaker_wav if speaker_wav else None
        self.speaker_wav = str(wav) if wav and wav.exists() else None
        self._model_loaded()

    @classmethod
    def _model_loaded(cls):
        import os
        with cls._lock:
            if cls._model is None:
                os.environ["COQUI_TOS_AGREED"] = "1"          # uživatel souhlasil s CPML 2026-12-04
                os.environ.setdefault("TTS_HOME", str(MODELS_DIR / "xtts"))
                os.environ.setdefault("HF_HOME", str(MODELS_DIR / "hf"))   # model z Hugging Face na disk D
                os.environ.setdefault("HF_HUB_DISABLE_XET", "1")           # Xet stahování se zasekávalo
                import torch
                from TTS.api import TTS
                import TTS.tts.models.xtts as xm

                def _load_audio(path, sampling_rate):   # vzorová nahrávka bez FFmpeg (torchcodec ho chce)
                    import soundfile as sf
                    import torchaudio
                    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
                    audio = torch.from_numpy(data.mean(axis=1)).unsqueeze(0)
                    if sr != sampling_rate:
                        audio = torchaudio.functional.resample(audio, sr, sampling_rate)
                    return audio.clip_(-1, 1)

                xm.load_audio = _load_audio
                dev = "cuda" if torch.cuda.is_available() else "cpu"
                # model přímo ze složky na D (HF_HOME nestačí – huggingface_hub už načetl Whisper s výchozí cestou)
                from huggingface_hub import snapshot_download
                cache = str(MODELS_DIR / "hf" / "hub")
                try:
                    path = snapshot_download("tts-hub/XTTS-v2", cache_dir=cache, local_files_only=True)
                except Exception:  # noqa: BLE001
                    path = snapshot_download("tts-hub/XTTS-v2", cache_dir=cache)
                cls._model = TTS(model_path=path, config_path=os.path.join(path, "config.json")).to(dev)
                try:                                # rozehřátí grafiky – jinak první věta trvá ~20 s
                    cls._model.tts(text="Dobrý den.", language="cs", speaker="Damien Black")
                except Exception:  # noqa: BLE001
                    pass
        return cls._model

    _ORD = ["", "prvního", "druhého", "třetího", "čtvrtého", "pátého", "šestého", "sedmého", "osmého",
            "devátého", "desátého", "jedenáctého", "dvanáctého", "třináctého", "čtrnáctého", "patnáctého",
            "šestnáctého", "sedmnáctého", "osmnáctého", "devatenáctého", "dvacátého"]

    @classmethod
    def _numbers_to_words(cls, text: str) -> str:
        """Čísla → česká slova (XTTS sám neumí české řadové číslovky a spadne)."""
        from num2words import num2words

        def ordinal(n: int) -> str:
            if n <= 20:
                return cls._ORD[n]
            tens = {2: "dvacátého", 3: "třicátého"}.get(n // 10)
            return f"{tens} {cls._ORD[n % 10]}".strip() if tens else num2words(n, lang="cs")

        def num(s: str) -> str:
            s = s.replace(" ", "")
            if "," in s or "." in s:
                a, b = re.split(r"[,.]", s, maxsplit=1)
                return f"{num2words(int(a), lang='cs')} celá {num2words(int(b), lang='cs')}"
            return num2words(int(s), lang="cs")

        text = text.replace("°C", " stupňů").replace("°", " stupňů").replace("%", " procent")
        text = text.replace("~", "asi ").replace("$", " dolarů").replace("€", " eur").replace("Kč", "korun")
        text = re.sub(r"\b(\d{1,2}):(\d{2})\b", r"\1 \2", text)            # 10:30 → deset třicet
        text = re.sub(r"(?<!\w)[−-](?=\d)", "minus ", text)
        months = ["", "ledna", "února", "března", "dubna", "května", "června", "července", "srpna",
                  "září", "října", "listopadu", "prosince"]
        text = re.sub(r"\b(\d{1,2})\.\s?(\d{1,2})\.(?:\s?(\d{4}))?",            # 4. 12. 2026 → čtvrtého prosince …
                      lambda m: (f"{ordinal(int(m.group(1)))} {months[int(m.group(2))]}"
                                 + (f" {m.group(3)}" if m.group(3) else ""))
                      if 1 <= int(m.group(2)) <= 12 else m.group(0), text)
        text = re.sub(r"\b(\d{1,2})\.(?=\s*[a-záčďéěíňóřšťúůýž])", lambda m: ordinal(int(m.group(1))), text)
        text = re.sub(r"\d+(?:[,.]\d+)?", lambda m: num(m.group(0)), text)
        return text

    def synth(self, text):
        m = self._model_loaded()
        text = self._numbers_to_words(text)
        kw ={"speaker_wav": self.speaker_wav} if self.speaker_wav else {"speaker": self.speaker}
        with self._lock:
            wav = m.tts(text=text, language=self.language, temperature=self.temperature, **kw)
        a = np.clip(np.asarray(wav, dtype=np.float32), -1, 1)
        return (a * 32767).astype(np.int16), 24000


class EdgeTTS(BaseTTS):
    """Hlasy Microsoft Edge (zdarma, neoficiální – může přestat fungovat)."""
    name = "edge"

    def __init__(self, voice: str):
        self.voice = voice

    def synth(self, text):
        import edge_tts
        import miniaudio

        async def fetch() -> bytes:
            data = b""
            async for chunk in edge_tts.Communicate(text, self.voice).stream():
                if chunk["type"] == "audio":
                    data += chunk["data"]
            return data

        mp3 = asyncio.run(fetch())
        dec = miniaudio.decode(mp3, output_format=miniaudio.SampleFormat.SIGNED16,
                               nchannels=1, sample_rate=24000)
        return np.frombuffer(dec.samples, dtype=np.int16), 24000


class WindowsTTS(BaseTTS):
    """Vestavěný hlas Windows (pro češtinu musí být nainstalovaný český hlas)."""
    name = "windows"

    def __init__(self):
        import pyttsx3

        self.engine = pyttsx3.init()
        for v in self.engine.getProperty("voices"):
            if "czech" in v.name.lower() or "cs" in str(v.languages).lower() or "jakub" in v.name.lower():
                self.engine.setProperty("voice", v.id)
                break

    def speak(self, text, interrupt_hotkey=None):
        self.engine.say(clean_for_speech(text))
        self.engine.runAndWait()
        return True


class OpenAITTS(BaseTTS):
    name = "openai"

    def __init__(self, model: str, voice: str, key: str, instructions: str | None = None):
        from openai import OpenAI

        self.client = OpenAI(api_key=key)
        self.model, self.voice = model, voice
        self.instructions = instructions or "Mluv česky, klidně a sebevědomě jako britský komorník."

    def synth(self, text):
        kwargs = {"instructions": self.instructions} if "gpt-4o" in self.model else {}
        r = self.client.audio.speech.create(model=self.model, voice=self.voice, input=text,
                                            response_format="pcm", **kwargs)
        return np.frombuffer(r.content, dtype=np.int16), 24000


class RealtimeTTS(BaseTTS):
    """Hlasy OpenAI přes Realtime API (gpt-realtime-2.1-mini). Náhrada za gpt-4o-mini-tts,
    který OpenAI 6. 1. 2027 vypíná. Jedno trvalé spojení; každá věta = samostatná odpověď
    mimo konverzaci (conversation: none), takže se nehromadí historie."""
    name = "openai"
    READER = ("Jsi předčítač. Dostaneš text a přečteš ho nahlas česky PŘESNĚ slovo od slova. "
              "Nic nepřidávej, na text neodpovídej, nekomentuj ho a neptej se. ")

    def __init__(self, model: str, voice: str, key: str, instructions: str | None = None):
        self.model, self.voice, self.key = model, voice, key
        self.instructions = instructions or "Mluv klidně a sebevědomě jako britský komorník."
        self.ws = None
        self.lock = threading.Lock()

    def _connect(self) -> None:
        import json

        from websockets.sync.client import connect

        self.ws = connect(f"wss://api.openai.com/v1/realtime?model={self.model}",
                          additional_headers={"Authorization": f"Bearer {self.key}"},
                          max_size=None, open_timeout=15)
        self.ws.send(json.dumps({"type": "session.update", "session": {
            "type": "realtime", "instructions": self.READER + self.instructions,
            "output_modalities": ["audio"],
            "audio": {"output": {"format": {"type": "audio/pcm", "rate": 24000}, "voice": self.voice}}}}))

    def _once(self, text: str) -> np.ndarray:
        import base64
        import json
        import time

        if self.ws is None:
            self._connect()
        self.ws.send(json.dumps({"type": "response.create", "response": {
            "conversation": "none", "output_modalities": ["audio"],
            "input": [{"type": "message", "role": "user",
                       "content": [{"type": "input_text", "text": f"Přečti přesně:\n{text}"}]}]}}))
        chunks: list[bytes] = []
        deadline = time.time() + 30
        while True:
            msg = json.loads(self.ws.recv(timeout=max(1.0, deadline - time.time())))
            t = msg.get("type", "")
            if t in ("response.output_audio.delta", "response.audio.delta"):
                chunks.append(base64.b64decode(msg["delta"]))
            elif t == "response.done":
                status = (msg.get("response") or {}).get("status")
                if status not in (None, "completed") and not chunks:
                    raise RuntimeError(f"Realtime hlas: odpověď {status}")
                break
            elif t == "error":
                raise RuntimeError(f"Realtime hlas: {(msg.get('error') or {}).get('message', msg)}")
        return np.frombuffer(b"".join(chunks), dtype=np.int16)

    def synth(self, text):
        with self.lock:
            try:
                return self._once(text), 24000
            except Exception:  # noqa: BLE001 – spojení mohlo po nečinnosti spadnout → jednou znovu
                try:
                    if self.ws:
                        self.ws.close()
                except Exception:  # noqa: BLE001
                    pass
                self.ws = None
                return self._once(text), 24000


class GeminiTTS(BaseTTS):
    """Hlasy Gemini (Charon, Puck, Kore…) – stejné jako v Gemini Live. Při chybě/limitu mluví Edge Antonín."""
    name = "gemini"

    def __init__(self, model: str, voice: str, key: str | None):
        if not key:
            raise RuntimeError("Chybí GEMINI_API_KEY v .env")
        self.model, self.voice, self.key = model, voice, key
        self.fallback = EdgeTTS("cs-CZ-AntoninNeural")
        self.blocked_until = 0.0        # po vyčerpání limitu (429) chvíli rovnou Antonín, bez zdržování

    def synth(self, text):
        import base64
        import io
        import time
        import wave

        import httpx

        if time.time() < self.blocked_until:
            return self.fallback.synth(text)
        try:
            r = httpx.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
                headers={"x-goog-api-key": self.key}, timeout=30, json={   # klíč v hlavičce, ne v adrese (logy)
                    "contents": [{"parts": [{"text": text}]}],
                    "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                        "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": self.voice}}}}})
            r.raise_for_status()
            part = r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
            raw = base64.b64decode(part["data"])
            if raw[:4] == b"RIFF":                                   # WAV s hlavičkou
                with wave.open(io.BytesIO(raw)) as w:
                    return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16), w.getframerate()
            m = re.search(r"rate=(\d+)", part.get("mimeType", ""))   # holé PCM16
            return np.frombuffer(raw, dtype=np.int16), int(m.group(1)) if m else 24000
        except Exception as e:  # noqa: BLE001
            if isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 429:
                self.blocked_until = time.time() + 3600
                print("\033[90m  (hlas Gemini: vyčerpaný limit – hodinu mluví záložní Antonín)\033[0m")
            else:
                print(f"\033[90m  (hlas Gemini nefunguje: {type(e).__name__} – mluví záložní Antonín)\033[0m")
            return self.fallback.synth(text)


class SafeTTS(BaseTTS):
    """Obal hlavního hlasu: když selže (výpadek internetu, limit), mluví Edge Antonín,
    když nejde ani ten, místní XTTS na grafice (bez internetu), a úplně naposled Piper Jirka."""

    def __init__(self, main: BaseTTS):
        self.main = main
        self.name = main.name
        self._backups: dict[str, BaseTTS] = {}
        self.main_blocked_until = 0.0     # po selhání chvíli rovnou záloha, ať se nečeká na každé větě

    def _backup(self, kind: str) -> BaseTTS:
        if kind not in self._backups:
            self._backups[kind] = {"edge": lambda: EdgeTTS("cs-CZ-AntoninNeural"),
                                   "xtts": lambda: XTTS(),
                                   "piper": lambda: PiperTTS("cs_CZ-jirka-medium")}[kind]()
        return self._backups[kind]

    def synth(self, text):
        import time

        if time.time() >= self.main_blocked_until:
            try:
                return self.main.synth(text)
            except Exception as e:  # noqa: BLE001
                self.main_blocked_until = time.time() + 60
                print(f"\033[90m  (hlas {self.name} nejde: {type(e).__name__} – mluví záloha)\033[0m")
        kinds = [k for k in ("edge", "xtts", "piper") if k != self.main.name]
        for kind in kinds:
            try:
                return self._backup(kind).synth(text)
            except Exception as e:  # noqa: BLE001
                print(f"\033[90m  (záložní hlas {kind} nejde: {type(e).__name__})\033[0m")
        raise RuntimeError("Nefunguje žádný hlas.")


class ElevenLabsTTS(BaseTTS):
    name = "elevenlabs"

    def __init__(self, voice_id: str, key: str, model: str):
        if not voice_id:
            raise SystemExit("[tts] Doplň voice_id pro ElevenLabs v config.yaml.")
        self.voice_id, self.key, self.model = voice_id, key, model

    def synth(self, text):
        import httpx

        r = httpx.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{self.voice_id}",
            params={"output_format": "pcm_24000"},
            headers={"xi-api-key": self.key},
            json={"text": text, "model_id": self.model},
            timeout=60,
        )
        r.raise_for_status()
        return np.frombuffer(r.content, dtype=np.int16), 24000
