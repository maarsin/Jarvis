"""GPT Realtime – řeč dovnitř, řeč ven v jednom modelu (rychlé odpovědi).

Oslovení "Jarvisi" dál hlídá lokální Whisper. Teprve věta pro Jarvise se pošle jako zvuk
(turn-based: append → commit → response.create), odpověď se přehrává hned jak přichází.
Nástroje fungují stejně jako u běžného mozku (jarvis.tools).
"""
from __future__ import annotations

import base64
import json
import queue
import threading
import time

import keyboard
import numpy as np
import sounddevice as sd

from . import events, tools
from .brains.openai_compat import ONCE_PER_ANSWER
from .config import api_key, provider_settings

OUT_SR = 24000          # Realtime posílá i přijímá PCM16 24 kHz mono


def _resample(audio: np.ndarray, src: int, dst: int) -> np.ndarray:
    if src == dst or audio.size == 0:
        return audio
    n = int(len(audio) * dst / src)
    return np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)


class RealtimeEngine:
    def __init__(self, cfg: dict, system_prompt_fn, confirm, on_tool=None, hotkey: str | None = None):
        name, s = provider_settings(cfg, "realtime")
        if name != "openai":
            raise SystemExit("Realtime zatím umí jen provider 'openai'.")
        self.key = api_key(s)
        from .brains import CURRENT, profiles
        prof = profiles(cfg).get(CURRENT.get("profile") or "") or {}
        self.model = prof.get("model") or s.get("model", "gpt-realtime-2.1-mini")   # GPT Live+ = plný model
        self.cfg = cfg
        self.voice = s.get("voice", "cedar")
        self.system_prompt_fn = system_prompt_fn     # vrací aktuální instrukce (čas, paměť…)
        self.confirm = confirm
        self.on_tool = on_tool or (lambda n, a, r: None)
        self.hotkey = hotkey
        self.ws = None
        self.inbox: "queue.Queue[dict]" = queue.Queue()
        self.lock = threading.Lock()
        self.tool_seconds = 0.0
        self.first_audio = None

    # ---------------------------------------------------------- spojení
    def connect(self) -> None:
        from websockets.sync.client import connect

        url = f"wss://api.openai.com/v1/realtime?model={self.model}"
        self.ws = connect(url, additional_headers={"Authorization": f"Bearer {self.key}"},
                          max_size=None, open_timeout=15)
        self.inbox = queue.Queue()
        threading.Thread(target=self._reader, args=(self.ws,), daemon=True).start()
        self._send({"type": "session.update", "session": self._session()})

    TOOL_NOTE = ("\nKdyž voláš nástroj, který chvíli trvá (pošta, kalendář, web, agent, tabulka), "
                 "řekni NEJDŘÍV jen jedno krátké slovo, třeba „Moment.“ nebo „Kouknu.“, a hned pak nástroj zavolej.")

    def _instructions(self) -> str:
        return self.system_prompt_fn() + self.TOOL_NOTE

    def _session(self) -> dict:
        return {
            "type": "realtime",
            "instructions": self._instructions(),
            "output_modalities": ["audio"],
            "audio": {
                "input": {"format": {"type": "audio/pcm", "rate": OUT_SR}, "turn_detection": None},
                "output": {"format": {"type": "audio/pcm", "rate": OUT_SR}, "voice": self.voice},
            },
            "tools": tools.schemas("realtime"),
            "tool_choice": "auto",
        }

    def _reader(self, ws) -> None:
        try:
            for msg in ws:
                self.inbox.put(json.loads(msg))
        except Exception as e:  # noqa: BLE001
            self.inbox.put({"type": "_closed", "error": str(e)})
        else:
            self.inbox.put({"type": "_closed", "error": "spojení ukončeno"})

    def _send(self, obj: dict) -> None:
        self.ws.send(json.dumps(obj))

    def _ensure(self) -> None:
        from .voice import live_voice
        wanted = live_voice(self.cfg, "openai", self.voice)
        if wanted != self.voice:                     # v HUD se přepnul hlas → nové spojení s novým hlasem
            self.voice = wanted
            self.close()
        if self.ws is None:
            self.connect()
            return
        try:
            self.ws.ping(timeout=5)
        except Exception:  # noqa: BLE001
            self.ws = None
            self.connect()

    def close(self) -> None:
        try:
            if self.ws:
                self.ws.close()
        finally:
            self.ws = None

    # ---------------------------------------------------------- dotazy
    def ask_audio(self, audio16k: np.ndarray) -> str:
        return self._retry(lambda: self._ask_audio(audio16k))

    def ask_text(self, text: str) -> str:
        return self._retry(lambda: self._ask_text(text))

    def _retry(self, fn) -> str:
        """Spojení mohlo po nečinnosti spadnout – jednou se znovu připojit a zkusit znovu."""
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            if not any(k in type(e).__name__ for k in ("Connection", "Closed", "Timeout")) \
                    and "close" not in str(e).lower():
                raise
            self.close()
            return fn()

    def _ask_audio(self, audio16k: np.ndarray) -> str:
        """Pošle větu jako zvuk (16 kHz float32) a přehraje odpověď. Vrací přepis odpovědi."""
        with self.lock:
            self._ensure()
            self._refresh_instructions()
            pcm = (np.clip(_resample(audio16k, 16000, OUT_SR), -1, 1) * 32767).astype(np.int16).tobytes()
            for i in range(0, len(pcm), 48000):              # po ~1 s
                self._send({"type": "input_audio_buffer.append",
                            "audio": base64.b64encode(pcm[i:i + 48000]).decode()})
            self._send({"type": "input_audio_buffer.commit"})
            return self._respond()

    def _ask_text(self, text: str) -> str:
        with self.lock:
            self._ensure()
            self._refresh_instructions()
            self._send({"type": "conversation.item.create", "item": {
                "type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}})
            return self._respond()

    def _refresh_instructions(self) -> None:
        self._send({"type": "session.update",
                    "session": {"type": "realtime", "instructions": self._instructions()}})

    # ---------------------------------------------------------- odpověď
    def _respond(self) -> str:
        self.tool_seconds = 0.0
        self.first_audio = None
        t0 = time.time()
        transcript_all = []
        once_done: dict[str, str] = {}
        out = sd.OutputStream(samplerate=OUT_SR, channels=1, dtype="int16")
        out.start()
        events.stop_speaking.clear()
        interrupted = False
        try:
            for _round in range(8):                           # kola s voláním nástrojů
                self._send({"type": "response.create"})
                calls, transcript, done = [], [], False
                while not done:
                    try:
                        ev = self.inbox.get(timeout=30)
                    except queue.Empty:
                        raise TimeoutError("Realtime neodpovídá.")
                    t = ev.get("type", "")
                    if t in ("response.output_audio.delta", "response.audio.delta"):
                        if interrupted:
                            continue
                        if self.first_audio is None:
                            self.first_audio = time.time() - t0
                            events.emit("state", value="speaking")
                        pcm = np.frombuffer(base64.b64decode(ev["delta"]), dtype=np.int16)
                        out.write(pcm)
                        if pcm.size:
                            events.emit("out_level", value=min(1.0, float(np.sqrt(np.mean(
                                (pcm.astype(np.float32) / 32768) ** 2))) * 5))
                        if events.stop_speaking.is_set() or (self.hotkey and keyboard.is_pressed(self.hotkey)):
                            interrupted = True
                            self._send({"type": "response.cancel"})
                            out.abort()
                    elif t in ("response.output_audio_transcript.delta", "response.audio_transcript.delta"):
                        transcript.append(ev.get("delta", ""))
                    elif t == "response.function_call_arguments.done":
                        calls.append(ev)
                    elif t == "response.done":
                        done = True
                    elif t == "error":
                        err = ev.get("error", {})
                        if "no active response" in str(err.get("message", "")).lower():
                            continue
                        raise RuntimeError(f"Realtime chyba: {err.get('message', err)}")
                    elif t == "_closed":
                        self.ws = None
                        raise ConnectionError(ev.get("error"))
                transcript_all.append("".join(transcript))
                if interrupted or not calls:
                    break
                for c in calls:                                # spusť nástroje a vrať výsledky
                    try:
                        args = json.loads(c.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    events.emit("state", value="thinking")
                    if c["name"] in ONCE_PER_ANSWER and c["name"] in once_done:
                        result = once_done[c["name"]]
                    else:
                        s = time.time()
                        result = tools.execute(c["name"], args, self.confirm)
                        self.tool_seconds += time.time() - s
                        once_done[c["name"]] = result
                    self.on_tool(c["name"], args, result)
                    self._send({"type": "conversation.item.create", "item": {
                        "type": "function_call_output", "call_id": c["call_id"], "output": result}})
            if not interrupted:
                # dohrát, co je ve zvukovém bufferu
                time.sleep(max(0.0, out.latency) + 0.05)
        finally:
            try:
                out.stop() if not interrupted else None
                out.close()
            except Exception:  # noqa: BLE001
                pass
            events.emit("state", value="idle")
        if interrupted:
            events.emit("tool", name="přerušeno", status="⏹")
        return " ".join(x for x in transcript_all if x).strip()
