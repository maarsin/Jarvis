"""Gemini Live – Googlí obdoba GPT Realtime (řeč dovnitř i ven v jednom modelu).

Stejné rozhraní jako RealtimeEngine: ask_audio(), ask_text(), first_audio, tool_seconds, close().
Oslovení "Jarvisi" hlídá lokální Whisper; Gemini dostane jen větu pro Jarvise (ruční začátek/konec řeči).
"""
from __future__ import annotations

import base64
import json
import os
import queue
import threading
import time

import keyboard
import numpy as np
import sounddevice as sd

from . import events, tools
from .brains.openai_compat import ONCE_PER_ANSWER

URL = ("wss://generativelanguage.googleapis.com/ws/"
       "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent?key={key}")
OUT_SR = 24000           # Gemini vrací PCM16 24 kHz
IN_SR = 16000            # a chce PCM16 16 kHz

_ALLOWED = {"type", "description", "enum", "properties", "required", "items", "nullable", "format"}


def _clean_schema(s: dict) -> dict:
    """JSON schema → podmnožina, kterou Gemini functionDeclarations přijme."""
    out = {k: v for k, v in s.items() if k in _ALLOWED}
    if "properties" in out:
        out["properties"] = {k: _clean_schema(v) for k, v in out["properties"].items()}
        if not out["properties"]:
            return {}
    if "items" in out:
        out["items"] = _clean_schema(out["items"])
    if not out.get("required"):
        out.pop("required", None)
    return out


def function_declarations() -> list[dict]:
    decls = []
    for t in tools.TOOLS.values():
        d = {"name": t.name, "description": t.description}
        params = _clean_schema(t.parameters)
        if params:
            d["parameters"] = params
        decls.append(d)
    return decls


class GeminiLiveEngine:
    def __init__(self, cfg: dict, system_prompt_fn, confirm, on_tool=None, hotkey: str | None = None):
        s = dict(((cfg.get("realtime") or {}).get("providers") or {}).get("gemini") or {})
        env = s.get("api_key_env", "GEMINI_API_KEY")
        self.key = os.getenv(env)
        if not self.key:
            raise RuntimeError(f"Chybí {env} v .env")
        self.model = s.get("model", "gemini-3.1-flash-live-preview")
        self.cfg = cfg
        self.voice = s.get("voice", "Charon")
        self.system_prompt_fn = system_prompt_fn
        self.confirm = confirm
        self.on_tool = on_tool or (lambda n, a, r: None)
        self.hotkey = hotkey
        self.ws = None
        self.inbox: "queue.Queue[dict]" = queue.Queue()
        self.lock = threading.Lock()
        self.tool_seconds = 0.0
        self.first_audio = None
        self.connected_at = 0.0

    # ---------------------------------------------------------- spojení
    def connect(self) -> None:
        from websockets.sync.client import connect

        self.ws = connect(URL.format(key=self.key), max_size=None, open_timeout=15)
        self.inbox = queue.Queue()
        threading.Thread(target=self._reader, args=(self.ws,), daemon=True).start()
        self._send({"setup": {
            "model": f"models/{self.model}",
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": self.voice}}},
            },
            "systemInstruction": {"parts": [{"text": self.system_prompt_fn()}]},
            "tools": [{"functionDeclarations": function_declarations()}],
            "outputAudioTranscription": {},
            "realtimeInputConfig": {"automaticActivityDetection": {"disabled": True}},
        }})
        ev = self._wait(lambda e: "setupComplete" in e, timeout=15)
        if ev is None:
            raise ConnectionError("Gemini Live nepotvrdil spojení.")
        self.connected_at = time.time()

    def _reader(self, ws) -> None:
        try:
            for msg in ws:
                self.inbox.put(json.loads(msg))
        except Exception as e:  # noqa: BLE001
            self.inbox.put({"_closed": str(e)})
        else:
            self.inbox.put({"_closed": getattr(ws, "close_reason", None) or "spojení ukončeno"})

    def _send(self, obj: dict) -> None:
        self.ws.send(json.dumps(obj))

    def _wait(self, pred, timeout: float = 30):
        end = time.time() + timeout
        while time.time() < end:
            try:
                ev = self.inbox.get(timeout=max(0.1, end - time.time()))
            except queue.Empty:
                return None
            if "_closed" in ev:
                self.ws = None
                raise ConnectionError(f"Gemini Live: {ev['_closed']}")
            if pred(ev):
                return ev
        return None

    def _ensure(self) -> None:
        from .voice import live_voice
        wanted = live_voice(self.cfg, "gemini", self.voice)
        changed = wanted != self.voice                # v HUD se přepnul hlas → nové spojení
        self.voice = wanted
        # Live relace mají omezenou délku – po 8 minutách raději navázat novou
        if changed or self.ws is None or time.time() - self.connected_at > 8 * 60:
            self.close()
            self.connect()

    def close(self) -> None:
        try:
            if self.ws:
                self.ws.close()
        except Exception:  # noqa: BLE001
            pass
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
        with self.lock:
            self._ensure()
            pcm = (np.clip(audio16k, -1, 1) * 32767).astype(np.int16).tobytes()
            self._send({"realtimeInput": {"activityStart": {}}})
            for i in range(0, len(pcm), 32000):               # po ~1 s
                self._send({"realtimeInput": {"audio": {
                    "data": base64.b64encode(pcm[i:i + 32000]).decode(),
                    "mimeType": f"audio/pcm;rate={IN_SR}"}}})
            self._send({"realtimeInput": {"activityEnd": {}}})
            return self._respond()

    def _ask_text(self, text: str) -> str:
        with self.lock:
            self._ensure()
            self._send({"clientContent": {"turns": [{"role": "user", "parts": [{"text": text}]}],
                                          "turnComplete": True}})
            return self._respond()

    # ---------------------------------------------------------- odpověď
    def _respond(self) -> str:
        self.tool_seconds = 0.0
        self.first_audio = None
        t0 = time.time()
        transcript: list[str] = []
        once_done: dict[str, str] = {}
        out = sd.OutputStream(samplerate=OUT_SR, channels=1, dtype="int16")
        out.start()
        events.stop_speaking.clear()
        interrupted = False
        try:
            while True:
                try:
                    ev = self.inbox.get(timeout=40)
                except queue.Empty:
                    raise TimeoutError("Gemini Live neodpovídá.")
                if "_closed" in ev:
                    self.ws = None
                    raise ConnectionError(f"Gemini Live: {ev['_closed']}")
                if "toolCall" in ev:
                    responses = []
                    for fc in ev["toolCall"].get("functionCalls", []):
                        events.emit("state", value="thinking")
                        if fc["name"] in ONCE_PER_ANSWER and fc["name"] in once_done:
                            result = once_done[fc["name"]]          # podruhé nespouštět ani neptat
                        else:
                            s = time.time()
                            result = tools.execute(fc["name"], fc.get("args") or {}, self.confirm)
                            self.tool_seconds += time.time() - s
                            once_done[fc["name"]] = result
                        self.on_tool(fc["name"], fc.get("args") or {}, result)
                        responses.append({"id": fc.get("id"), "name": fc["name"],
                                          "response": {"result": json.loads(result)}})
                    self._send({"toolResponse": {"functionResponses": responses}})
                    continue
                sc = ev.get("serverContent")
                if not sc:
                    continue
                for part in (sc.get("modelTurn") or {}).get("parts", []):
                    data = (part.get("inlineData") or {}).get("data")
                    if data and not interrupted:
                        if self.first_audio is None:
                            self.first_audio = time.time() - t0
                            events.emit("state", value="speaking")
                        pcm = np.frombuffer(base64.b64decode(data), dtype=np.int16)
                        out.write(pcm)
                        if pcm.size:
                            events.emit("out_level", value=min(1.0, float(np.sqrt(np.mean(
                                (pcm.astype(np.float32) / 32768) ** 2))) * 5))
                        if events.stop_speaking.is_set() or (self.hotkey and keyboard.is_pressed(self.hotkey)):
                            interrupted = True
                            out.abort()
                if (sc.get("outputTranscription") or {}).get("text"):
                    transcript.append(sc["outputTranscription"]["text"])
                if sc.get("turnComplete"):
                    break
            if not interrupted:
                time.sleep(max(0.0, out.latency) + 0.05)
        finally:
            try:
                if not interrupted:
                    out.stop()
                out.close()
            except Exception:  # noqa: BLE001
                pass
            events.emit("state", value="idle")
        if interrupted:
            events.emit("tool", name="přerušeno", status="⏹")
        return "".join(transcript).strip()
