"""JARVIS – spouštěcí bod.  Použití:  python main.py"""
from __future__ import annotations

import json
import os
import random
import time
from pathlib import Path
import re
import sys
import threading

from jarvis import briefing, events, tools
from jarvis.brains import create_brain
from jarvis.scheduler import STORE
from jarvis.config import load_config
from jarvis.guard import Guard
from jarvis.prompt import system_prompt

CYAN, YELLOW, GREY, RESET = "\033[96m", "\033[93m", "\033[90m", "\033[0m"


def _as_text(item) -> str:
    """Položka seznamu z YAML jako text (věta s dvojtečkou bez uvozovek se načte jako slovník)."""
    if isinstance(item, dict):
        return " ".join(f"{k}: {v}" for k, v in item.items())
    return str(item)


def make_prompt(cfg: dict) -> str:
    prompt = system_prompt(cfg["assistant_name"], cfg["language"], cfg.get("personality"),
                           cfg.get("mode", "text"))
    if cfg.get("signature"):
        prompt += (f"\nE-maily podepisuj jménem: {cfg['signature']} "
                   f"(nikdy nepiš zástupné texty typu [podpis]).")
    return prompt


def describe_action(name: str, args: dict) -> str:
    """Celá potvrzovací otázka pro nebezpečnou akci (čte se nahlas)."""
    if name == "power":
        what = {"shutdown": "vypnout počítač", "restart": "restartovat počítač",
                "sleep": "uspat počítač"}.get(args.get("action"), "změnit napájení")
        return f"Opravdu mám {what}?"
    if name == "close_app":
        return f"Opravdu mám zavřít {args.get('name', 'aplikaci')}?"
    if name == "run_powershell":
        return (f"Pozor, příkaz pro PowerShell zní: {args.get('command', '')} … Konec příkazu. "
                f"Opravdu ho mám spustit?")
    if name == "type_text":
        return f"Mám napsat: {args.get('text', '')} … a odeslat to Enterem?"
    if name == "reply_email":
        komu = "všem" if args.get("reply_all") else "odesílateli"
        return (f"Odpověď {komu} zní: {args.get('text', '')} … Konec textu. Mám ji odeslat?")
    if name == "delete_email":
        return (f"Mám smazat e-mail {args.get('_popis') or 'číslo ' + str(args.get('cislo'))}? "
                f"Půjde do Odstraněné pošty.")
    if name == "unsubscribe_email":
        return f"Mám otevřít odhlášení odběru u e-mailu {args.get('_popis') or 'číslo ' + str(args.get('cislo'))}?"
    if name == "delegate_to_agent":
        return f"Mám předat agentovi úkol: {args.get('ukol', '')}?"
    if name == "send_email":
        return (f"E-mail pro {args.get('to')}, předmět {args.get('subject')}. Text zní: "
                f"{args.get('text', '')} … Konec textu. Mám ho odeslat?")
    if name == "ha_control":
        import re as _re
        co = _re.sub(r"\s*\[[^\]]*\]", "", args.get("zarizeni", "")) or args.get("nazev", "")
        akce = {"otevrit": "otevřít", "zavrit": "zavřít", "odemknout": "odemknout", "zamknout": "zamknout",
                "prepnout": "přepnout"}.get(args.get("akce"), args.get("akce"))
        return f"Opravdu mám {akce}: {co}?"
    return f"Opravdu mám provést akci {name}?"


def spoken_action(name: str, args: dict) -> str | None:
    """Krátká verze potvrzení pro hlas (celý text je vidět v HUD). None = číst celé."""
    if name == "send_email":
        to = re.sub(r"\s*\(.*?\)", "", str(args.get("to", "")))      # jméno bez adresy
        return f"E-mail pro {to}, předmět {args.get('subject')}, máš na obrazovce. Mám ho poslat?"
    if name == "reply_email":
        komu = "všem" if args.get("reply_all") else "odesílateli"
        return f"Odpověď {komu} máš na obrazovce. Mám ji odeslat?"
    return None


def confirm_in_terminal(name: str, args: dict) -> bool:
    print(f"{YELLOW}⚠  Jarvis chce provést: {name} {json.dumps(args, ensure_ascii=False)}{RESET}")
    return input(f"{YELLOW}   Povolit? [a/N] {RESET}").strip().lower() in ("a", "ano", "y", "yes")


def log_tool(name: str, args: dict, result: str) -> None:
    status = json.loads(result).get("status", "?")
    print(f"{GREY}  ↳ {name}({json.dumps(args, ensure_ascii=False)}) → {status}{RESET}")
    events.emit("tool", name=name, status=status)


def run_text(cfg: dict) -> None:
    brain = create_brain(cfg, make_prompt(cfg), confirm_in_terminal)
    brain.on_tool = log_tool
    STORE.start()

    def print_reminders():
        while True:
            item = STORE.due.get()
            print(f"\n{YELLOW}⏰ Připomínka: {item['text']}{RESET}\nTy: ", end="", flush=True)

    threading.Thread(target=print_reminders, daemon=True).start()
    print(f"{CYAN}{cfg['assistant_name']} online  (mozek: {brain.provider} / {brain.model}){RESET}")
    print(f"{GREY}Příkazy: /reset = nový rozhovor, /tools = seznam nástrojů, /konec = ukončit{RESET}\n")
    while True:
        try:
            text = input("Ty: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text:
            continue
        if text in ("/konec", "/exit", "/quit"):
            break
        if text == "/reset":
            brain.reset()
            print(f"{GREY}Paměť rozhovoru vymazána.{RESET}")
            continue
        if text == "/tools":
            for t in tools.TOOLS.values():
                print(f"  {'⚠ ' if t.dangerous else '  '}{t.name}: {t.description}")
            continue
        try:
            answer = brain.ask(text)
        except Exception as e:  # noqa: BLE001
            answer = f"[chyba] {type(e).__name__}: {e}"
        print(f"{CYAN}{cfg['assistant_name']}: {answer}{RESET}\n")
    print("Na shledanou, pane.")


def _start_watchdog(limit: float = 180.0) -> dict:
    """Když start trvá přes 3 minuty, zapíše výpis vláken do data/crash.log i do konzole – ať je vidět, kde visí."""
    state = {"step": "příprava", "done": False, "thread": threading.get_ident()}

    def watch():
        t0 = time.time()
        while not state["done"]:
            time.sleep(2)
            if time.time() - t0 > limit:
                break
        if state["done"]:
            return
        import faulthandler
        msg = (f"Start trvá nezvykle dlouho – visím u kroku: {state['step']}. Výpis je v data/crash.log, "
               "pošli ho prosím autorovi (nebo fotku této konzole).")
        print(f"{YELLOW}{msg}{RESET}")
        events.emit("jarvis", text=msg)
        try:
            with open(Path(__file__).parent / "data" / "crash.log", "a", encoding="utf-8") as f:
                f.write(f"\n--- start visí u kroku: {state['step']} ({time.strftime('%H:%M:%S')}) ---\n")
                f.flush()
                faulthandler.dump_traceback(f, all_threads=True)
            import traceback
            frame = sys._current_frames().get(state["thread"])
            if frame is not None:                       # do konzole jen posledních pár řádků, kde start stojí
                print("".join(traceback.format_stack(frame)[-6:]))
        except Exception:  # noqa: BLE001
            pass
    threading.Thread(target=watch, daemon=True).start()
    return state


def run_voice(cfg: dict) -> None:
    import time

    from jarvis.voice import create_refine_stt, create_stt, create_tts
    from jarvis.voice.audio import chime
    from jarvis.voice.listener import Listener

    vcfg = cfg.get("voice", {}) or {}
    hotkey = vcfg.get("hotkey", "right ctrl")
    input_mode = vcfg.get("input", "wake_word")
    name = cfg["assistant_name"]
    from jarvis.config import ENV_WARNINGS
    for w in ENV_WARNINGS:                              # špatné řádky v .env – česky i v HUD
        events.emit("jarvis", text=f"⚠ {w}")
    print(f"{GREY}Načítám rozpoznávání řeči a hlas…{RESET}")
    startup = _start_watchdog()
    scfg = cfg.get("stt") or {}
    if scfg.get("provider") == "whisper_local":         # první spuštění: model řeči se teprve stahuje
        from jarvis.voice.stt import cuda_available
        wl = (scfg.get("providers") or {}).get("whisper_local") or {}
        wmodel, size = str(wl.get("model", "")), "asi 3 GB"
        if wl.get("device", "cuda") != "cuda" or not cuda_available():     # bez NVIDIA jen malý model
            wmodel, size = (wmodel if wmodel in ("tiny", "base", "small") else "small"), "asi 0,5 GB"
        wdir = Path(__file__).parent / "models" / "whisper"
        if wmodel and not any(p.name.endswith("-" + wmodel) for p in wdir.glob("models--*")):
            msg = (f"Poprvé stahuji model pro rozpoznávání řeči ({size}). Podle rychlosti internetu "
                   "to trvá 5 až 30 minut – nech mě běžet, příště už naběhnu rychle.")
            print(f"{YELLOW}{msg}{RESET}")
            events.emit("jarvis", text=msg)
    startup["step"] = "rozpoznávání řeči (Whisper)"
    print(f"{GREY}  • rozpoznávání řeči…{RESET}")
    stt = create_stt(cfg)
    startup["step"] = "hlas"
    print(f"{GREY}  • hlas…{RESET}")
    tts = create_tts(cfg)
    startup["step"] = "mikrofon"
    print(f"{GREY}  • mikrofon…{RESET}")
    listener = Listener(stt, input_mode, hotkey, vcfg.get("wake_words"),
                        vcfg.get("follow_up_seconds", 8), vcfg.get("silence_seconds", 0.9),
                        vcfg.get("mic_threshold"))
    listener.refine_stt = create_refine_stt(cfg)
    if vcfg.get("collect_wakeword"):        # úryvky pro přetrénování detektoru "Jarvisi" (jen místně)
        listener.collect_dir = str(Path(__file__).parent / "data" / "wakeword" / "auto")
    listener.follow_up_min_level = float(vcfg.get("follow_up_min_level", 2.2))
    listener.direct_level = float(vcfg.get("direct_level", 4.0))     # 0 = vždy chtít oslovení

    def confirm_voice(tool_name: str, args: dict) -> bool | None:
        print(f"{YELLOW}⚠  Jarvis chce provést: {tool_name} {json.dumps(args, ensure_ascii=False)}{RESET}")
        question = describe_action(tool_name, args)          # celé znění – v HUD ke kontrole
        short = spoken_action(tool_name, args)                # nahlas jen krátce
        events.drain(events.confirm_answer)
        events.emit("confirm", question=question)
        events.emit("state", value="confirm")
        if short:
            tts.speak(f"{short} Po pípnutí řekni ano, ne, nebo přečti.")
        else:
            tts.speak(f"{question} Po pípnutí řekni ano, nebo ne.")
        for _ in range(3):
            if events.confirm_answer.empty():
                chime()
            answer = listener.ask_yes_no()
            if answer != "read":
                break
            tts.speak(f"{question} Po pípnutí řekni ano, nebo ne.")
        else:
            answer = None
        events.emit("confirm_done", answer=answer)
        if answer is None:
            tts.speak("Nerozuměl jsem, takže to radši neudělám.")
        print(f"{YELLOW}   → {'POTVRZENO' if answer else ('ZAMÍTNUTO' if answer is False else 'NEROZUMĚL')}{RESET}")
        events.emit("state", value="thinking")
        return answer

    brain = create_brain(cfg, make_prompt(cfg), confirm_voice)
    brain.on_tool = log_tool
    guard = Guard(cfg.get("guard"))
    user_name = cfg.get("user_name")
    from jarvis.tools import page
    page.speak_fn = lambda t: speak(t, clear=False, interrupt_hotkey=hotkey)
    STORE.start()
    from jarvis.tools import agent as agent_tool
    listener.should_abort = lambda: (not STORE.due.empty() or not events.typed.empty()
                                     or not events.confirm_answer.empty() or not agent_tool.RESULTS.empty())

    def speak(text: str, clear: bool = True, **kw) -> bool:
        if clear:
            events.stop_speaking.clear()
        events.emit("state", value="speaking")
        try:
            ok = tts.speak(text, **kw)
            if not ok:
                events.emit("tool", name="přerušeno", status="⏹")
            return ok
        finally:
            events.emit("state", value="idle")

    IGNORE_HINTS = ("z televize", "nic nedělám", "nic nebudu dělat", "cizí konverzace",
                    "cizí rozhovor", "nebylo to pro mě", "nebylo určeno mně")

    def is_ignore(answer: str) -> bool:
        a = answer.strip()
        if a.strip(".…") == "":
            return True
        # pojistka: krátký komentář "to byla televize, nic nedělám" bez použití nástroje
        return (len(a) < 140 and getattr(brain, "tool_seconds", 1) == 0
                and any(h in a.lower() for h in IGNORE_HINTS))

    def say(answer: str) -> None:
        if not answer.strip() and getattr(brain, "tool_seconds", 0) > 0:
            answer = "Hotovo."                          # něco udělal, ale nic neřekl – potvrdit
        if is_ignore(answer):                           # mozek usoudil, že to nebylo pro něj
            print(f"{GREY}  (nesmyslný útržek – ignoruji){RESET}\n")
            events.emit("tool", name="ignoruji útržek", status="—")
            for i in range(len(brain.history) - 1, -1, -1):   # ať si ho nepamatuje v rozhovoru
                if brain.history[i]["role"] == "user":
                    del brain.history[i:]
                    break
            return
        print(f"{CYAN}{name}: {answer}{RESET}\n")
        try:
            speak(answer, interrupt_hotkey=hotkey)      # nejdřív mluví…
        finally:
            events.emit("jarvis", text=answer)          # …a až pak vypíše přepis
        # Když se Jarvis ptá, počkej na odpověď déle (bez nutnosti oslovení)
        asked = answer.rstrip().endswith("?")
        listener.start_follow_up(vcfg.get("question_wait_seconds", 20) if asked else None, question=asked)

    def fallback_answer(text: str, err: Exception) -> str:
        """Zvolený režim selhal (kredit, výpadek) → zkus výchozí režim a řekni proč."""
        from jarvis.brains import CURRENT, apply_profile
        default = cfg["brain"].get("default_profile")
        current = CURRENT.get("profile")
        msg = str(err)
        low = msg.lower()
        if "402" in msg or "balance" in low:
            reason = "došel tam kredit"
        elif "429" in msg or "quota" in low or "rate" in low:
            reason = "vyčerpal bezplatný limit"
        elif "503" in msg or "overload" in low or "unavailable" in low:
            reason = "je teď přetížený"
        else:
            reason = "nefunguje"
        if not default or current == default:
            return f"Omlouvám se, nastala chyba: {type(err).__name__}."
        try:
            # zahodit nedokončený tah z historie a zkusit znovu výchozím režimem
            for i in range(len(brain.history) - 1, -1, -1):
                if brain.history[i]["role"] == "user":
                    del brain.history[i:]
                    break
            apply_profile(brain, cfg, default)
            events.emit("tool", name=f"režim {current} {reason} → přepínám na {default}", status="↩")
            return f"Režim {current} {reason}, tak jsem přepnul na {default}. " + brain.ask(text)
        except Exception as e2:  # noqa: BLE001
            return f"Omlouvám se, nastala chyba: {type(e2).__name__}."

    rt_holder: dict = {}             # engine → instance (GPT Realtime / Gemini Live)

    def realtime():
        from jarvis.brains import CURRENT
        kind = CURRENT.get("engine", "realtime")
        # GPT Live a GPT Live+ mají každý vlastní spojení (jiný model)
        slot = kind if kind == "gemini_live" else f"realtime:{CURRENT.get('profile') or ''}"
        if slot not in rt_holder:
            if kind == "gemini_live":
                from jarvis.gemini_live import GeminiLiveEngine as Engine
            else:
                from jarvis.realtime import RealtimeEngine as Engine
            rt_holder[slot] = Engine(cfg, lambda: brain._system()["content"], confirm_voice, log_tool, hotkey)
        rt_holder["engine"] = rt_holder[slot]
        return rt_holder[slot]

    def in_realtime_mode() -> bool:
        from jarvis.brains import CURRENT
        return CURRENT.get("engine") in ("realtime", "gemini_live")

    def greet_realtime(greeting: str) -> bool:
        """V režimu Realtime/Gemini Live řekne pozdrav hlasem toho režimu (ne jiným TTS hlasem)."""
        if not in_realtime_mode():
            return False
        try:
            events.emit("state", value="speaking")
            realtime().ask_text(f"Systém: právě jsi byl spuštěn. Pozdrav uživatele přesně touto větou "
                                f"a nic jiného neříkej ani nedělej: „{greeting}“")
            return True
        except Exception as e:  # noqa: BLE001
            print(f"{YELLOW}[realtime] pozdrav selhal ({type(e).__name__}) – řeknu ho běžným hlasem{RESET}")
            return False
        finally:
            events.emit("state", value="idle")

    def on_wake() -> None:
        # v Realtime/Gemini Live jen pípne – jiný hlas než odpovědi by zněl divně
        if in_realtime_mode():
            from jarvis.voice.audio import chime
            chime()
        else:
            speak("Ano?")

    def ask_realtime(text: str, audio) -> bool:
        """Odpověď přes GPT Realtime (mluví sám). False = selhalo, použij běžný mozek."""
        from jarvis.memory import MEMORY
        t = time.time()
        mem_before = len(MEMORY.items)
        events.emit("state", value="thinking")
        try:
            rt = realtime()
            answer = rt.ask_audio(audio) if audio is not None else rt.ask_text(text)
        except Exception as e:  # noqa: BLE001
            print(f"{YELLOW}[realtime] {type(e).__name__}: {e} – odpovím běžným režimem{RESET}")
            events.emit("tool", name=f"realtime selhal ({type(e).__name__})", status="↩")
            return False
        # pojistka: hlasový model občas řekne „zapamatuju“, ale nástroj remember nezavolá
        if text and re.search(r"\bzapamatuj", text, re.I) and len(MEMORY.items) == mem_before:
            fact = re.sub(r"[,.]?\s*\bzapamatuj(te)?\s+si(\s+to)?\b[,.:]?", "", text, flags=re.I).strip(" ,.")
            if len(fact) > 5:
                item = MEMORY.add(f"Uživatel řekl: {fact}")
                print(f"{GREY}  (pojistka paměti: uloženo [{item['id']}] {item['text']}){RESET}")
                events.emit("tool", name="remember (pojistka)", status="done")
        rt = rt_holder["engine"]
        label = "Gemini Live" if type(rt).__name__ == "GeminiLiveEngine" else "Realtime"
        lt = listener.timings
        parts = [f"přepis {lt['stt']:.1f}s"] if lt.get("stt") else []
        if lt.get("refine"):
            parts.append(f"přesný přepis {lt['refine']:.1f}s")
        parts += [f"{label}: první zvuk {rt.first_audio:.1f}s" if rt.first_audio else label,
                  f"celkem {time.time() - t:.1f}s"]
        if rt.tool_seconds >= 0.1:
            parts.append(f"nástroje {rt.tool_seconds:.1f}s")
        print(f"{GREY}  ⏱ {' · '.join(parts)}{RESET}")
        events.emit("timing", text=" · ".join(parts))
        listener.timings.clear()
        if re.search(r"function\s*:\s*\w+|\{\s*question\s*:", answer or ""):
            # hlasový model vypsal volání nástroje jako text → zahodit, odpoví běžný mozek
            print(f"{YELLOW}[{label}] zamotal se (vypsal příkazy jako text) – odpovím běžným režimem{RESET}")
            events.emit("tool", name=f"{label} se zamotal → odpovídá režim GPT", status="↩")
            return False
        if answer and answer.strip().strip(".…") == "":      # "…" = útržek, ignorováno
            events.emit("tool", name="ignoruji útržek", status="—")
            return True
        if answer:
            print(f"{CYAN}{name}: {answer}{RESET}\n")
            events.emit("jarvis", text=answer)
        asked = answer.rstrip().endswith("?")
        listener.start_follow_up(vcfg.get("question_wait_seconds", 20) if asked else None, question=asked)
        return True

    def ask_and_say(text: str, audio=None) -> None:
        from jarvis.brains import CURRENT
        if CURRENT.get("engine") in ("realtime", "gemini_live") and ask_realtime(text, audio):
            return
        t = time.time()
        events.emit("state", value="thinking")
        try:
            answer = brain.ask(text)
        except Exception as e:  # noqa: BLE001
            print(f"[chyba] {e}")
            answer = fallback_answer(text, e)
        tm = listener.timings
        parts = [f"přepis {tm.get('stt', 0):.1f}s"]
        if "refine" in tm:
            parts.append(f"přesný přepis {tm['refine']:.1f}s")
        total = time.time() - t
        tool_s = getattr(brain, "tool_seconds", 0.0)
        parts.append(f"AI {total - tool_s:.1f}s")
        if tool_s >= 0.1:
            parts.append(f"nástroje {tool_s:.1f}s")
        print(f"{GREY}  ⏱ {' · '.join(parts)}{RESET}")
        events.emit("timing", text=" · ".join(parts))
        tm.clear()
        say(answer)

    def briefing_and_music() -> None:
        """Ranní briefing a po něm náhodná písnička (soundtracky, devadesátky, moderní)."""
        ask_and_say(briefing.request(user_name))
        if not cfg.get("briefing_music", True):        # config.yaml: briefing_music: false = bez písničky
            return
        try:
            from jarvis.tools.music import play_music
            song = play_music(nahodne=True)
            print(f"{GREY}  🎵 {song}{RESET}")
            events.emit("tool", name=f"po briefingu: {song}", status="done")
        except Exception as e:  # noqa: BLE001
            print(f"{YELLOW}[hudba po briefingu] {type(e).__name__}: {e}{RESET}")

    def announce_agent() -> None:
        """Agent na pozadí doběhl → ohlásit výsledek (a zapsat do rozhovoru pro navazující dotazy)."""
        while not agent_tool.RESULTS.empty():
            r = agent_tool.RESULTS.get()
            head = "Agent je hotový." if r["ok"] else "Agent narazil na problém."
            print(f"{YELLOW}🤖 {head} ({r['seconds']:.0f} s) {r['result']}{RESET}")
            events.emit("tool", name=f"agent hotov za {r['seconds']:.0f} s", status="done" if r["ok"] else "failed")
            links_txt = "; ".join(f"{l['nazev']}: {l['url']}" for l in r.get("links") or [])
            from jarvis.memory import save_agent_result
            save_agent_result(r["task"], r["result"], r.get("links") or [])
            if rt_holder.get("gemini_live"):           # Gemini Live převezme nové instrukce až po novém spojení
                rt_holder["gemini_live"].close()
            brain.history.append({"role": "assistant",
                                  "content": f"[Výsledek agenta k úkolu '{r['task']}']: {r['result']}"
                                             + (f" [Odkazy: {links_txt}]" if links_txt else "")})
            try:
                speak(f"{head} {r['result']}", interrupt_hotkey=hotkey)
            finally:
                events.emit("jarvis", text=f"{head} {r['result']}", links=r.get("links") or [])
            listener.start_follow_up()

    def announce_reminders() -> None:
        while not STORE.due.empty():
            item = STORE.due.get()
            msg = f"{user_name + ', p' if user_name else 'P'}řipomínám: {item['text']}."
            print(f"{YELLOW}⏰ {msg}{RESET}")
            events.emit("reminder", text=msg)
            speak(msg)
            listener.start_follow_up()

    refine_info = f" + přesný: {type(listener.refine_stt).__name__}" if listener.refine_stt else ""
    startup["done"] = True
    print(f"{CYAN}{name} online  (mozek: {brain.provider}/{brain.model} | STT: {stt.device}{refine_info} | hlas: {tts.name}){RESET}")
    if input_mode == "push_to_talk":
        print(f"{GREY}Drž [{hotkey}] a mluv, pusť pro odeslání.{RESET}")
    else:
        print(f"{GREY}Oslov ho „Jarvisi, …“ (nebo drž [{hotkey}]). "
              f"{vcfg.get('follow_up_seconds', 8)} s po odpovědi můžeš navázat bez oslovení.{RESET}")
    print(f"{GREY}[{hotkey}] během odpovědi = přerušit. Ctrl+C = konec.{RESET}")
    mic_name = ""
    try:
        import sounddevice as sd
        mic_name = sd.query_devices(kind='input')['name']
        print(f"{GREY}Mikrofon: {mic_name}{RESET}\n")
    except Exception as e:  # noqa: BLE001
        print(f"{YELLOW}Mikrofon nenalezen: {e}{RESET}\n")
    try:
        if briefing.due_today():
            briefing.mark_done()
            briefing_and_music()
        else:
            greetings = [_as_text(g) for g in (cfg.get("greetings") or [])]
            if greetings:
                g = random.choice(greetings)
                if not greet_realtime(g):
                    speak(g)
                events.emit("jarvis", text=g)
        events.emit("ready", profile=getattr(brain, "model", ""), stt=stt.device, mic=mic_name,
                    refine=bool(listener.refine_stt))
        while True:
            announce_reminders()
            announce_agent()
            audio = None
            if not events.typed.empty():                 # příkaz napsaný v HUD
                text = events.typed.get()
            else:
                events.emit("state", value="listening")
                text = listener.next_command(on_wake=on_wake)
                audio = listener.last_audio
            if not text:
                continue
            print(f"Ty: {text}")
            events.last_user_text = text
            events.emit("user", text=text)
            if guard.match(text):
                line = guard.line()
                print(f"{CYAN}🛡  {name}: {line}{RESET}\n")
                speak(line)
                events.emit("jarvis", text=line, guard=True)
                continue
            if briefing.is_trigger(text):
                briefing_and_music()
                continue
            from jarvis import attachments
            files = attachments.take()
            if files:                                    # přiložené soubory → poznámka pro mozek
                print(f"{GREY}  📎 přiloženo: {', '.join(p.name for p in files)}{RESET}")
                events.emit("attachments", files=[str(p) for p in files])
                text, audio = attachments.note(files) + text, None   # Live režim dostane text, ne zvuk
            ask_and_say(text, audio)
    except KeyboardInterrupt:
        pass
    print("Měj se, šéfe.")


def test_voice(cfg: dict) -> None:
    """Rychlý test: řekne větu a pak 4 s nahrává a vypíše přepis."""
    from jarvis.voice import create_stt, create_tts
    from jarvis.voice.audio import record_seconds

    tts = create_tts(cfg)
    print(f"Hlas: {tts.name}")
    tts.speak("Ahoj, tady Jarvis. Test hlasu. Teď mluv ty, poslouchám.")
    stt = create_stt(cfg)
    print(f"STT běží na: {stt.device}.  Mluv 4 sekundy…")
    print("Přepis:", stt.transcribe(record_seconds(4)))


def main() -> None:
    if sys.stdout is not None:            # pythonw (HUD bez konzole) stdout nemá
        sys.stdout.reconfigure(encoding="utf-8")
    cfg = load_config()
    args = sys.argv[1:]
    if "--mode" in args:
        cfg["mode"] = args[args.index("--mode") + 1]
    use_hud = (cfg.get("hud") or {}).get("enabled", True) and "--no-hud" not in args
    if "--test-voice" in args:
        test_voice(cfg)
        return
    from jarvis import single
    wait_pid = os.environ.pop("JARVIS_WAIT_PID", None)
    if wait_pid:                          # restart z okna Nastavení – počkat, až starý Jarvis skončí
        import psutil
        try:
            psutil.Process(int(wait_pid)).wait(timeout=15)
        except (psutil.Error, ValueError):
            pass
    if single.already_running():
        print(f"{YELLOW}Jarvis už běží v jiném okně. Zavři ho, nebo použij to okno.{RESET}")
        if sys.stdout is None:            # bez konzole – ukaž hlášku oknem
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, "Jarvis už běží.", "JARVIS", 0x40)
        return
    single.claim()
    from jarvis import logfile
    logfile.start()
    import atexit
    import faulthandler
    _crash = open(Path(__file__).parent / "data" / "crash.log", "a", encoding="utf-8")
    _crash.write(f"\n===== Start {time.strftime('%Y-%m-%d %H:%M:%S')} pid {os.getpid()} =====\n")
    _crash.flush()
    faulthandler.enable(_crash, all_threads=True)       # pád uvnitř knihoven (bez Python chyby)
    atexit.register(lambda: print(f"{GREY}[konec] Jarvis se ukončil.{RESET}"))

    def _dump_watch():                                  # data/dump.flag → výpis, kde Jarvis zrovna je
        flag = Path(__file__).parent / "data" / "dump.flag"
        while True:
            time.sleep(1)
            if flag.exists():
                flag.unlink(missing_ok=True)
                _crash.write(f"\n--- výpis vláken {time.strftime('%H:%M:%S')} ---\n")
                _crash.flush()
                faulthandler.dump_traceback(_crash, all_threads=True)
                _crash.flush()
    threading.Thread(target=_dump_watch, daemon=True).start()
    tools.load_all()
    from jarvis.tools import weather
    weather.DEFAULT_CITY = cfg.get("location", weather.DEFAULT_CITY)
    from jarvis import vision
    vision.configure(cfg)
    from jarvis.tools import email_outlook
    email_outlook.CLIENT = (cfg.get("email") or {}).get("client", "new")
    email_outlook.PROVIDER = (cfg.get("email") or {}).get("provider", "outlook")
    if cfg.get("signature"):
        os.environ["JARVIS_SIGNATURE"] = str(cfg["signature"])     # jméno odesílatele v Gmailu
    if email_outlook.PROVIDER == "off":                          # pošta vypnutá → nástroje na e-maily pryč
        for n in ("check_email", "read_email", "search_email", "delete_email", "unsubscribe_email",
                  "save_contact", "find_open_email", "reply_email", "send_email", "draft_email"):
            tools.TOOLS.pop(n, None)
    from jarvis.tools import home_assistant
    if not home_assistant.configured():                          # bez adresy a tokenu HA nástroje nenabízet
        for n in ("ha_list", "ha_control"):
            tools.TOOLS.pop(n, None)
    from jarvis.tools import credit
    credit.CFG = cfg
    from jarvis.tools import agent as agent_tool
    agent_tool.CFG = cfg
    # Do popisů přepínačů doplnit skutečné názvy, ať model nesplete mozek s hlasem
    from jarvis.brains import profiles
    from jarvis.voice import voice_profiles
    if "switch_mode" in tools.TOOLS:
        tools.TOOLS["switch_mode"].description += (
            f" Režimy MOZKU: {', '.join(profiles(cfg))}. (Hlasy {', '.join(voice_profiles(cfg))} "
            f"přepíná switch_voice.)")
    if "switch_voice" in tools.TOOLS:
        tools.TOOLS["switch_voice"].description += (
            f" Cokoli z {', '.join(profiles(cfg))} je režim mozku → switch_mode.")

    def _backup():
        try:
            from jarvis.backup import run_if_due
            p = run_if_due(cfg)
            if p:
                print(f"{GREY}💾 Záloha uložena: {p}{RESET}")
        except Exception as e:  # noqa: BLE001
            print(f"{YELLOW}Záloha selhala: {e}{RESET}")
    threading.Thread(target=_backup, daemon=True).start()
    mode = cfg.get("mode", "text")
    if mode == "text":
        run_text(cfg)
    elif mode == "voice" and use_hud:
        from jarvis.hud import run_hud
        run_hud(cfg, lambda: run_voice(cfg))
    elif mode == "voice":
        run_voice(cfg)
    elif mode == "realtime":
        raise SystemExit("Režim 'realtime' zatím není hotový (fáze 3).")
    else:
        raise SystemExit(f"Neznámý režim '{mode}'.")


if __name__ == "__main__":
    main()
