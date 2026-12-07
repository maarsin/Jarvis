"""Nahrávání z mikrofonu (push-to-talk) a přehrávání s možností přerušení."""
from __future__ import annotations

import io
import time
import wave

import keyboard
import numpy as np
import sounddevice as sd

SR = 16000  # Whisper chce 16 kHz mono
WAKE_IDLE = 15.0   # po kolika sekundách ticha sluchátka „usnou“ (Corsair HS65)
WAKE_LEAD = 0.6    # kolik ticha pustit před řečí, aby se stihla probudit
_last_end = 0.0    # kdy naposledy dohrál zvuk


def record_while_held(hotkey: str, min_seconds: float = 0.3) -> np.ndarray | None:
    """Počká na stisk klávesy, nahrává dokud je držená. Vrací float32 16 kHz mono."""
    while not keyboard.is_pressed(hotkey):
        time.sleep(0.02)
    frames: list[np.ndarray] = []

    def cb(indata, _frames, _time, _status):
        frames.append(indata.copy())

    with sd.InputStream(samplerate=SR, channels=1, dtype="float32", callback=cb):
        while keyboard.is_pressed(hotkey):
            time.sleep(0.02)
    if not frames:
        return None
    audio = np.concatenate(frames)[:, 0]
    return audio if len(audio) >= SR * min_seconds else None


def record_seconds(seconds: float) -> np.ndarray:
    audio = sd.rec(int(seconds * SR), samplerate=SR, channels=1, dtype="float32")
    sd.wait()
    return audio[:, 0]


def to_wav_bytes(audio: np.ndarray, sr: int = SR) -> bytes:
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def beep(freq: float = 880, seconds: float = 0.12, volume: float = 0.25) -> None:
    """Krátké pípnutí – signál 'teď mluv ty'."""
    sr = 24000
    t = np.arange(int(sr * seconds)) / sr
    tone = np.sin(2 * np.pi * freq * t) * volume
    fade = np.minimum(1, np.minimum(t, seconds - t) / 0.01)   # bez lupnutí
    lead = np.zeros(int(sr * 0.3))       # zvuková karta při startu spolkne začátek → nejdřív ticho
    sig = np.concatenate([lead, tone * fade, np.zeros(int(sr * 0.05))])
    sd.play((sig * 32767).astype(np.int16), sr)   # int16 jako řeč – float32 krátký zvuk sluchátka nehrála
    sd.wait()
    global _last_end
    _last_end = time.time()


def chime(volume: float = 0.35) -> None:
    """Teplé měkké "dum-dum" (jako marimba) – signál 'poslouchám, mluv'."""
    sr = 24000
    sig = np.zeros(int(sr * 0.6))
    for i, f in enumerate((392.0, 587.33)):                     # G4 → D5
        t = np.arange(int(sr * 0.45)) / sr
        env = np.minimum(1, t / 0.005) * np.exp(-t * 9)
        note = (np.sin(2 * np.pi * f * t) + 0.2 * np.sin(2 * np.pi * f * 4 * t) * np.exp(-t * 30)) * env
        s = int(sr * 0.13 * i)
        sig[s:s + len(note)] += note
    sig *= 0.6
    lead = np.zeros(int(sr * 0.3))                              # sluchátka spolknou začátek
    out = np.concatenate([lead, sig * volume, np.zeros(int(sr * 0.05))])
    sd.play((np.clip(out, -1, 1) * 32767).astype(np.int16), sr)
    sd.wait()
    global _last_end
    _last_end = time.time()


def play(samples: np.ndarray, sr: int, interrupt_hotkey: str | None = None) -> bool:
    """Přehraje zvuk. Stiskem interrupt_hotkey jde přerušit. Vrací False při přerušení."""
    from .. import events

    if samples.size == 0:
        return True
    if events.stop_speaking.is_set():
        return False
    global _last_end
    flat = samples.reshape(-1)
    if time.time() - _last_end > WAKE_IDLE:            # sluchátka po pauze usnou a spolknou začátek věty
        flat = np.concatenate([np.zeros(int(sr * WAKE_LEAD), dtype=flat.dtype), flat])
    scale = 32768.0 if flat.dtype == np.int16 else 1.0
    win = int(sr * 0.05)
    sd.play(flat, sr)
    t0 = time.time()
    time.sleep(0.05)
    while sd.get_stream().active:
        if (interrupt_hotkey and keyboard.is_pressed(interrupt_hotkey)) or events.stop_speaking.is_set():
            sd.stop()
            _last_end = time.time()
            return False
        pos = int((time.time() - t0) * sr)                     # hlasitost právě hraného místa → ekvalizér
        chunk = flat[pos:pos + win].astype(np.float32) / scale
        if chunk.size:
            events.emit("out_level", value=min(1.0, float(np.sqrt(np.mean(chunk ** 2))) * 5))
        time.sleep(0.04)
    events.emit("out_level", value=0.0)
    _last_end = time.time()
    return True
