"""Poslech: oslovení "Jarvisi" (bez rukou) nebo push-to-talk, a hlasové potvrzování."""
from __future__ import annotations

import difflib
import re
import time
import unicodedata

import keyboard
import numpy as np
import sounddevice as sd

from .. import events
from .audio import SR, record_while_held

BLOCK = int(SR * 0.03)  # 30 ms

# Věty, které si Whisper občas "vymyslí" z ticha nebo šumu
HALLUCINATIONS = ("titulky", "děkuji za pozornost", "děkuji za sledování", "www.", "napište do komentářů")

GREETINGS = {"hej", "hey", "ahoj", "cau", "hele", "haló", "halo", "ty", "dobry", "den", "no", "tak"}

# Jen jednoznačný souhlas. Slovesa z příkazů ("zavři", "vypni", "chci") sem NEPATŘÍ –
# přepis si může vymyslet celou větu s nimi a ta by se brala jako "ano".
YES = ("ano", "jo", "jop", "joo", "jasne", "jasan", "potvrzuji", "potvrzuju", "potvrzeno", "udelej to",
       "souhlasim", "presne", "yes", "klidne", "urcite", "muzes", "do toho", "ok", "okej", "oukej",
       "samozrejme")
MAX_CONFIRM_WORDS = 5     # delší věta není odpověď ano/ne
NO = ("ne", "nee", "nech to", "zrus", "stop", "nedelej")
READ = ("precti", "prectes", "precist", "precti to", "cti")     # "přečti" = přečíst celý text nahlas


def looks_czech(text: str) -> bool:
    """Jen latinka (vč. české diakritiky) – řecké, tamilské apod. přepisy jsou halucinace ze šumu."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return False
    latin = sum(1 for c in letters if "LATIN" in unicodedata.name(c, ""))
    return latin / len(letters) > 0.9


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return re.sub(r"[^\w\s]", " ", text).strip()


class Listener:
    def __init__(self, stt, mode: str = "wake_word", hotkey: str = "right ctrl",
                 wake_words: list[str] | None = None, follow_up_seconds: float = 8.0,
                 silence_seconds: float = 0.9, threshold: float | None = None):
        self.stt = stt
        self.mode = mode
        self.hotkey = hotkey
        stems = wake_words or ["jarvis", "dzarvis", "darvis", "jarwis", "jervis"]
        # slovo začínající kmenem: Jarvis, Jarvisi, Jarvise, Džarvisi…
        self.wake_re = re.compile(r"^(?:%s)\w*$" % "|".join(re.escape(normalize(w)) for w in stems))
        self.follow_up_seconds = follow_up_seconds
        self.silence_seconds = silence_seconds
        self.fixed_threshold = threshold          # z configu; None = automaticky
        self.noise_floor: float | None = None     # průběžně měřená hladina hluku (TV apod.)
        self.follow_up_until = 0.0
        self.follow_up_is_question = False
        self.should_abort = lambda: False         # main.py nastaví (čekající připomínky)
        self.refine_stt = None                    # přesný přepis vět pro Jarvise (main.py)
        self.last_audio = None                    # zvuk posledního příkazu (pro GPT Realtime)
        self.last_level = 0.0                     # hlasitost poslední promluvy (násobek prahu)
        self.follow_up_min_level = 2.2            # bez oslovení jen řeč aspoň takhle nad prahem
        self.direct_level = 4.0                   # tak hlasitá věta = povel i bez oslovení (0 = vypnuto)
        self.timings: dict[str, float] = {}       # měření pro záznam
        self.collect_dir: str | None = None       # sběr úryvků pro trénink detektoru "Jarvisi" (main.py)
        self.last_refined: str | None = None      # text z přesného přepisu (jen když opravdu proběhl)

    COLLECT_MAX = {"pos": 1500, "neg": 3000}

    def collect(self, audio, label: str, text: str) -> None:
        """Uloží úryvek do data/wakeword/auto/<pos|neg>/ – jen místně, pro přetrénování detektoru."""
        if not self.collect_dir or audio is None or len(audio) < SR * 0.3:
            return
        try:
            import json
            import os
            import soundfile as sf
            d = os.path.join(self.collect_dir, label)
            os.makedirs(d, exist_ok=True)
            if len(os.listdir(d)) >= self.COLLECT_MAX[label]:
                return
            name = time.strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}.wav"
            sf.write(os.path.join(d, name), np.asarray(audio, dtype=np.float32)[: SR * 6], SR)
            with open(os.path.join(self.collect_dir, "index.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({"file": f"{label}/{name}", "text": text,
                                    "level": round(self.last_level, 1)}, ensure_ascii=False) + "\n")
        except Exception as e:  # noqa: BLE001 – sběr nesmí nikdy shodit poslech
            print(f"\033[90m  (sběr úryvku selhal: {type(e).__name__})\033[0m")

    # ---------- nízká úroveň: zachycení jedné promluvy ----------
    NOISE_RATIO = 2.5
    MIN_THRESHOLD = 0.008

    @property
    def threshold(self) -> float:
        if self.fixed_threshold:
            return float(self.fixed_threshold)
        return max((self.noise_floor or 0.0) * self.NOISE_RATIO, self.MIN_THRESHOLD)

    def _update_noise(self, rms: float) -> None:
        # pomalý průměr hluku; rychleji roste (zapnutá TV), pomaleji klesá
        if self.noise_floor is None:
            self.noise_floor = rms
        else:
            if rms > self.threshold:
                a = 0.003   # hlasité bloky (řeč nebo nově zesílená TV) – učíme se jen pomalu
            else:
                a = 0.02 if rms > self.noise_floor else 0.01
            self.noise_floor += a * (rms - self.noise_floor)

    def _calibrate(self, stream) -> None:
        if self.noise_floor is None:
            levels = [float(np.sqrt(np.mean(stream.read(BLOCK)[0][:, 0] ** 2))) for _ in range(20)]
            self.noise_floor = float(np.median(levels))

    def capture(self, max_seconds: float = 20.0, timeout: float | None = None,
                allow_hotkey: bool = True) -> np.ndarray | None:
        """Počká na řeč (nebo stisk klávesy) a vrátí jednu promluvu. timeout = max. čekání na začátek.
        Vrátí None i tehdy, když self.should_abort() hlásí, že je potřeba něco říct (připomínka)."""
        with sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=BLOCK) as stream:
            self._calibrate(stream)
            pre_roll: list[np.ndarray] = []
            started, loud_blocks, silent, frames = False, 0, 0.0, []
            level_tick = 0
            loud_sum, loud_n = 0.0, 0
            t0 = time.time()
            while True:
                if not started and (self.should_abort() or events.mic_muted.is_set()):
                    return None
                if allow_hotkey and not started and keyboard.is_pressed(self.hotkey):
                    stream.stop()
                    self.last_level = 99.0           # držená klávesa = určitě mluvíš ty
                    return record_while_held(self.hotkey)
                block = stream.read(BLOCK)[0][:, 0].copy()
                rms = float(np.sqrt(np.mean(block ** 2)))
                level_tick += 1
                if level_tick % 3 == 0:                            # ~10× za sekundu pro HUD
                    events.emit("level", value=min(1.0, rms / (self.threshold * 4)), speaking=started)
                if not started:
                    pre_roll = (pre_roll + [block])[-25:]          # 750 ms před začátkem řeči
                    self._update_noise(rms)
                    loud_blocks = loud_blocks + 1 if rms > self.threshold else 0
                    if loud_blocks >= 3:
                        started, frames = True, list(pre_roll)
                    elif timeout and time.time() - t0 > timeout:
                        return None
                    continue
                frames.append(block)
                if rms >= self.threshold:
                    loud_sum += rms
                    loud_n += 1
                silent = silent + 0.03 if rms < self.threshold * 0.8 else 0.0
                if silent >= self.silence_seconds or len(frames) * 0.03 >= max_seconds:
                    # průměrná hlasitost řeči vůči prahu: blízký hlas v headsetu ≫ televize z dálky
                    self.last_level = (loud_sum / loud_n / self.threshold) if loud_n else 0.0
                    audio = np.concatenate(frames)
                    return audio if len(audio) > SR * 0.4 else None

    def transcribe(self, audio: np.ndarray | None) -> str:
        if audio is None:
            return ""
        t = time.time()
        text = self.stt.transcribe(audio)
        self.timings["stt"] = time.time() - t
        if any(h in text.lower() for h in HALLUCINATIONS):
            return ""
        return text

    # ---------- vysoká úroveň ----------
    def next_command(self, on_wake=None) -> str | None:
        """Vrátí další příkaz pro Jarvise, nebo None (nic/šum)."""
        if events.mic_muted.is_set():                # mikrofon vypnutý – vůbec neposlouchat
            self.last_audio = None
            time.sleep(0.2)
            return None
        if self.mode == "push_to_talk":
            while not keyboard.is_pressed(self.hotkey):
                if self.should_abort():
                    return None
                time.sleep(0.02)
            self.last_audio = record_while_held(self.hotkey)
            return self.transcribe(self.last_audio) or None

        audio = self.capture()
        self.last_audio = audio
        if audio is None:
            return None
        text = self.transcribe(audio)
        if not text:
            rej = getattr(self.stt, "last_rejected", "")
            words = rej.split()
            short_loud = (len(audio) <= SR * 3.5 and len(words) <= 4
                          and not any(p in rej.lower() for p in ("www.", "titulky")))
            if words and (short_loud or (len(words) <= 3
                                         and any(self.is_wake_word(normalize(w)) for w in words))):
                text = rej                       # krátké nejisté "Jarvisi?" – Whisper ho málem zahodil
            else:
                if rej:
                    print(f"\033[90m  (nejistý přepis, zahazuji: {rej[:80]})\033[0m")
                return None
        if time.time() < events.music_until and self.split_wake(text) is None:
            # hraje hudba – ze sluchátek prosakuje do mikrofonu (Whisper si pak vymýšlí názvy videí)
            print(f"\033[90m  (hraje hudba – bez oslovení ignoruji: {text})\033[0m")
            return None
        if time.time() < self.follow_up_until and self.split_wake(text) is None:
            # navazující věta bez oslovení – jen když mluvíš blízko do mikrofonu (ne televize z dálky)
            if self.last_level < self.follow_up_min_level:
                print(f"\033[90m  (bez oslovení a potichu – asi televize, ignoruji: {text} "
                      f"[hlasitost {self.last_level:.1f}× práh])\033[0m")
                return None
            # po běžné odpovědi jen celé věty (aspoň 2 slova); po otázce i "ano"/"ne"
            if self.follow_up_is_question or len(text.split()) >= 2:
                return self.refine(audio, text)
            print(f"\033[90m  (krátký útržek bez oslovení, ignoruji: {text})\033[0m")
            return None
        rest = self.split_wake(text)
        collected = False
        if (rest is None and self.refine_stt and len(audio) <= SR * 3.5
                and len(text.split()) <= 4):
            # krátká hlasitá věta přímo do mikrofonu – lokální Whisper "Jarvisi" často zkomolí
            self.last_refined = None
            better = self.refine(audio, text, force=True)
            if self.last_refined is not None:      # přesný přepis rozhodl → spolehlivý štítek pro sběr
                self.collect(audio, "pos" if self._has_wake(self.last_refined) else "neg", self.last_refined)
                collected = True
            if better and better != text:
                print(f"\033[90m  (přesný přepis krátké věty: {text} → {better})\033[0m")
                text = better
                rest = self.split_wake(text)
        if rest is None:
            # krátký útržek s oslovením kdekoli ("Dělá to Jarvis.") = jen oslovení
            words = text.split()
            if len(words) <= 3 and any(self.is_wake_word(normalize(w)) for w in words):
                rest = ""
        if rest is not None and not collected:
            self.collect(audio, "pos", text)
            collected = True
        if (rest is None and self.direct_level and self.last_level >= self.direct_level
                and len(normalize(text).split()) >= 2 and looks_czech(text)):
            # hlasitě přímo do headsetu = uživatel mluví na Jarvise (TV a lidé v místnosti mají 1–2×)
            from ..brains import CURRENT
            if CURRENT.get("engine") in ("realtime", "gemini_live"):
                better = text      # Live model dostane zvuk sám – placený přepis jen zdržoval (1–2 s)
            else:
                better = self.refine(audio, text, force=True) or text
            if len(normalize(better).split()) >= 2 and looks_czech(better):
                print(f"\033[90m  (bez oslovení, ale nahlas do mikrofonu [{self.last_level:.1f}×] – beru: "
                      f"{better})\033[0m")
                return self.split_wake(better) or better
        if rest is None:
            if not collected and len(text.split()) >= 5 and looks_czech(text):
                self.collect(audio, "neg", text)     # dlouhá cizí věta (TV, hovor) = jistě bez oslovení
            print(f"\033[90m  (bez oslovení, ignoruji: {text} [hlasitost {self.last_level:.1f}×])\033[0m")
            return None                          # mluvil někdo jiný / ne na Jarvise
        if rest:
            better = self.refine(audio, text)
            better_rest = self.split_wake(better)
            if better_rest:
                return better_rest
            if better_rest is None:                  # přesný přepis oslovení nenašel
                return better if better != text else rest
            # přesný přepis = jen "Jarvisi" (lokální si něco přimyslel) → pípni a poslouchej
        for _ in range(2):
            print(f"\033[90m  (oslovení „{text}“ – čekám na příkaz)\033[0m")
            if on_wake:
                on_wake()                        # jen "Jarvisi" -> "Ano?"/pípnutí a poslouchej dál
            audio = self.capture(timeout=12)
            self.last_audio = audio
            if audio is None:
                print("\033[90m  (po oslovení ticho)\033[0m")
                return None
            cmd = self.refine(audio, self.transcribe(audio))
            again = self.split_wake(cmd) if cmd else None
            if again is None:
                return cmd or None
            if again:                            # "Jarvisi, pusť hudbu" i po pípnutí
                return again
            text = cmd                           # zase jen "Jarvisi?" → pípni znovu
        return None

    def refine(self, audio, local_text: str, force: bool = False) -> str:
        """Přesnější přepis věty určené Jarvisovi (pokud je zapnutý), jinak lokální text.
        force=True: i v režimu Realtime/Gemini Live (hledání oslovení v krátké větě)."""
        if audio is None or not local_text or self.refine_stt is None:
            return local_text
        from ..brains import CURRENT
        if not force and CURRENT.get("engine") in ("realtime", "gemini_live"):
            return local_text          # zvuk stejně dostane hlasový model – placený přepis by byl zbytečný
        try:
            t = time.time()
            better = self.refine_stt.transcribe(audio).strip()
            self.timings["refine"] = time.time() - t
            if better and not looks_czech(better):
                print(f"\033[90m  (přesný přepis nevypadá česky: {better!r} – beru lokální)\033[0m")
                return local_text
            if better:
                self.last_refined = better
            return better or local_text
        except Exception as e:  # noqa: BLE001 – bez internetu zůstane lokální přepis
            print(f"\033[90m  (přesný přepis selhal: {type(e).__name__}, používám lokální)\033[0m")
            return local_text

    def _has_wake(self, text: str) -> bool:
        return self.split_wake(text) is not None or any(self.is_wake_word(w) for w in normalize(text).split())

    def split_wake(self, text: str) -> str | None:
        """Začíná-li věta oslovením (příp. po pozdravu), vrátí text za ním (může být ""). Jinak None."""
        words = text.split()
        i = 0
        while i < len(words) - 1 and normalize(words[i]) in GREETINGS:
            i += 1
        if not words:
            return None
        w1 = normalize(words[i])
        # rozdělené oslovení: "Jarve si …", "Jar visi …" (krátký začátek + "si"/"visi")
        if i + 1 < len(words) and len(w1) <= 6:
            w2 = normalize(words[i + 1])
            if w2 in ("si", "se", "sí", "isi", "visi", "vis") and self.is_wake_word(w1 + w2):
                return " ".join(words[i + 2:]).lstrip(",.!? ").strip()
        if self.is_wake_word(w1):
            return " ".join(words[i + 1:]).lstrip(",.!? ").strip()
        return None

    def is_wake_word(self, w: str) -> bool:
        """Oslovení i v pokřivené podobě z přepisu: Jarvisi, Džarvisi, Džarevě, Jervisi, Jarve si…"""
        if not w or len(w) < 4:
            return False
        if self.wake_re.match(w):
            return True
        if w.startswith(("dzar", "jarv", "jerv", "darv", "zarv", "jarw", "dzer",
                         "zadavesi", "zadavsi", "zadavisi", "dzadav")):   # "Žádavě si" = jeho Jarvisi
            return True
        return difflib.SequenceMatcher(None, w[:8], "jarvisi").ratio() >= 0.72

    def start_follow_up(self, seconds: float | None = None, question: bool = False) -> None:
        self.follow_up_until = time.time() + (seconds if seconds is not None else self.follow_up_seconds)
        self.follow_up_is_question = question

    def ask_yes_no(self, attempts: int = 2) -> bool | str | None:
        """Poslechne odpověď ano/ne. None = nerozuměl, "read" = chce přečíst celý text."""
        for _ in range(attempts):
            if not events.confirm_answer.empty():          # klik Ano/Ne v HUD
                return events.confirm_answer.get()
            if self.mode == "push_to_talk":
                audio = record_while_held(self.hotkey)
            else:
                audio = self.capture(timeout=12, max_seconds=6)
            if not events.confirm_answer.empty():
                return events.confirm_answer.get()
            text = self.refine(audio, self.transcribe(audio))
            n = normalize(text)
            print(f"\033[90m  (odpověď na potvrzení: {text or '— nic jsem neslyšel —'})\033[0m")
            if not n:
                continue
            words = n.split()
            if any(w in NO for w in words[:3]) or any(p in n for p in NO if " " in p):
                return False
            if any(w in READ for w in words[:3]):
                return "read"
            if len(words) > MAX_CONFIRM_WORDS:
                print("\033[90m  (dlouhá věta – nepovažuji za potvrzení)\033[0m")
                continue
            if any(w in YES for w in words[:3]) or any(p in n for p in YES if " " in p):
                return True
        return None
