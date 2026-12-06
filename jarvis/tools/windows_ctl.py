"""Diktování a ovládání oken: psaní textu, klávesové zkratky, scroll, přepínání oken."""
from __future__ import annotations

import ctypes
import re
import threading
import time
from ctypes import wintypes

import keyboard
import win32con
import win32gui

from . import tool

user32 = ctypes.WinDLL("user32", use_last_error=True)

# ---------- psaní libovolného textu (i s diakritikou) přes SendInput ----------
INPUT_KEYBOARD, KEYEVENTF_UNICODE, KEYEVENTF_KEYUP = 1, 0x0004, 0x0002
ULONG_PTR = ctypes.c_size_t


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _U(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def _send_unicode(text: str) -> None:
    for ch in text:
        if ch == "\n":
            keyboard.send("shift+enter")   # nový řádek bez odeslání zprávy
            continue
        code = ord(ch)
        units = [code] if code <= 0xFFFF else [0xD800 + ((code - 0x10000) >> 10), 0xDC00 + ((code - 0x10000) & 0x3FF)]
        for u in units:
            down = INPUT(INPUT_KEYBOARD, _U(ki=KEYBDINPUT(0, u, KEYEVENTF_UNICODE, 0, 0)))
            up = INPUT(INPUT_KEYBOARD, _U(ki=KEYBDINPUT(0, u, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)))
            arr = (INPUT * 2)(down, up)
            user32.SendInput(2, arr, ctypes.sizeof(INPUT))
        time.sleep(0.004)


def _active_title() -> str:
    return win32gui.GetWindowText(win32gui.GetForegroundWindow())


def _paste(text: str) -> bool:
    """Vloží text přes schránku (Ctrl+V) a pak schránku vrátí. False = nepovedlo se."""
    import win32clipboard as cb

    def get():
        try:
            cb.OpenClipboard()
            try:
                return cb.GetClipboardData(cb.CF_UNICODETEXT) if cb.IsClipboardFormatAvailable(cb.CF_UNICODETEXT) else None
            finally:
                cb.CloseClipboard()
        except Exception:  # noqa: BLE001
            return None

    def put(value: str) -> bool:
        for _ in range(5):                       # schránku může mít chvíli otevřenou jiná aplikace
            try:
                cb.OpenClipboard()
                try:
                    cb.EmptyClipboard()
                    cb.SetClipboardText(value, cb.CF_UNICODETEXT)
                    return True
                finally:
                    cb.CloseClipboard()
            except Exception:  # noqa: BLE001
                time.sleep(0.05)
        return False

    previous = get()
    if not put(text.replace("\n", "\r\n")):
        return False
    time.sleep(0.05)
    keyboard.send("ctrl+v")
    time.sleep(0.4)                              # ať aplikace stihne vložit, než schránku vrátíme
    if previous is not None:
        put(previous)
    return True


# ---------- hlídání posledního "uživatelova" okna ----------
# Když je v popředí okno Jarvise (konzole) nebo aplikace Claude, psaní by skončilo tam.
OWN_WINDOWS = ("jarvis", "claude", "windows powershell", "příkazový řádek", "command prompt")
_last_user_hwnd: int | None = None


def _is_own(title: str) -> bool:
    t = title.lower()
    return any(o in t for o in OWN_WINDOWS)


def _track_foreground() -> None:
    global _last_user_hwnd
    while True:
        try:
            hwnd = win32gui.GetForegroundWindow()
            title = win32gui.GetWindowText(hwnd)
            if title and not _is_own(title):
                _last_user_hwnd = hwnd
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.5)


threading.Thread(target=_track_foreground, daemon=True).start()


def force_foreground(hwnd: int) -> bool:
    """Přenese okno do popředí BEZ mačkání Altu (Alt by v aplikacích aktivoval menu).
    Trik: dočasně propojí vstup našeho vlákna s vláknem aktuálního okna v popředí."""
    import win32api
    import win32process

    if not hwnd or not win32gui.IsWindow(hwnd):
        return False
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    fg = win32gui.GetForegroundWindow()
    cur_tid = win32api.GetCurrentThreadId()
    fg_tid = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
    tgt_tid = win32process.GetWindowThreadProcessId(hwnd)[0]
    attached = []
    try:
        for tid in {fg_tid, tgt_tid}:
            if tid and tid != cur_tid and user32.AttachThreadInput(cur_tid, tid, True):
                attached.append(tid)
        win32gui.BringWindowToTop(hwnd)
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:  # noqa: BLE001
            pass
        user32.SetFocus(hwnd)
    finally:
        for tid in attached:
            user32.AttachThreadInput(cur_tid, tid, False)
    time.sleep(0.15)
    return win32gui.GetForegroundWindow() == hwnd


def _ensure_user_window() -> None:
    """Je-li v popředí Jarvis/Claude, vrátí fokus do posledního okna uživatele."""
    if _is_own(_active_title()) and _last_user_hwnd and win32gui.IsWindow(_last_user_hwnd):
        force_foreground(_last_user_hwnd)
        time.sleep(0.15)
    if _is_own(_active_title()):
        raise RuntimeError("Kurzor je v okně Jarvise. Klikni do okna, kam mám psát, a zkus to znovu.")
    _guard_not_shell()


# Bezpečnost: do příkazové řádky, PowerShellu, terminálu ani okna Spustit (Win+R) Jarvis nikdy
# nepíše ani nemačká klávesy – jinak by pokyn schovaný v e-mailu/na webu mohl spustit příkaz.
SHELL_PROCESSES = {"cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "openconsole.exe",
                   "conhost.exe", "wt.exe", "bash.exe", "wsl.exe", "mintty.exe", "powershell_ise.exe"}
RUN_DIALOG_TITLES = ("spustit", "run")


def _guard_not_shell() -> None:
    import psutil
    import win32process

    hwnd = win32gui.GetForegroundWindow()
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        pname = psutil.Process(pid).name().lower()
    except Exception:  # noqa: BLE001
        pname = ""
    title = win32gui.GetWindowText(hwnd).lower().strip()
    run_dialog = win32gui.GetClassName(hwnd) == "#32770" and title in RUN_DIALOG_TITLES
    if pname in SHELL_PROCESSES or run_dialog:
        raise PermissionError("Z bezpečnostních důvodů nepíšu do příkazové řádky, PowerShellu, terminálu "
                              "ani okna Spustit. Tohle musí uživatel udělat sám.")


@tool("Napíše text tam, kde má uživatel kurzor. VOLEJ JEN, když uživatel v této větě řekl 'piš', "
      "'napiš', 'nadiktuj' nebo 'dopiš'. Dvě situace: (1) DIKTOVÁNÍ 'piš: Ahoj Petře…' → napiš přesně "
      "nadiktovaný text (jen oprav interpunkci); (2) TVORBA 'napiš mi básničku / přání / text o…' → "
      "text sám vymysli (česky, s tvým humorem) a napiš ho. Samotný úryvek bez slova 'piš/napiš' "
      "(např. 'Na peši.') NIKDY nepiš. press_enter=true jen při 'a pošli' / 'odešli' / 'enter' "
      "(odeslání Enterem uživatel potvrdí).",
      {"text": {"type": "string"},
       "press_enter": {"type": "boolean", "optional": True}},
      danger_if=lambda a: bool(a.get("press_enter")))
def type_text(text: str, press_enter: bool = False) -> str:
    time.sleep(0.3)  # ať se uvolní klávesy (např. pravý Ctrl)
    _ensure_user_window()
    if not _paste(text):           # přes schránku je to spolehlivé i v novém Poznámkovém bloku
        _send_unicode(text)
    if press_enter:
        keyboard.send("enter")
    return f"Napsáno do okna '{_active_title()}'" + (" a odesláno Enterem." if press_enter else ".")


@tool("Stiskne klávesu nebo zkratku v aktivním okně. Příklady: 'enter', 'ctrl+w' (zavřít záložku), "
      "'ctrl+t' (nová záložka), 'ctrl+tab', 'alt+left' (zpět v prohlížeči), 'f5', 'backspace', "
      "'ctrl+z', 'space' (pauza videa), 'f' (celá obrazovka na YouTube), 'esc'.",
      {"keys": {"type": "string"},
       "times": {"type": "integer", "description": "kolikrát (výchozí 1)", "optional": True},
       "okno": {"type": "string", "description": "nejdřív přepnout do okna s tímto názvem (např. 'Audacity'); "
                                                 "když se teprve otevírá, chvíli počká", "optional": True}})
def press_keys(keys: str, times: int = 1, okno: str | None = None) -> str:
    parts = {k.strip().lower() for k in keys.replace("-", "+").split("+")}
    if parts & {"win", "windows", "left windows", "right windows", "lwin", "rwin", "super", "cmd", "meta"}:
        raise PermissionError("Zkratky s klávesou Windows z bezpečnostních důvodů nemačkám "
                              "(Win+R by otevřelo okno pro spouštění příkazů).")
    time.sleep(0.2)
    if okno:
        if not wait_and_focus(okno, timeout=10):
            raise LookupError(f"Okno '{okno}' jsem nenašel.")
        time.sleep(0.3)
    _ensure_user_window()
    for _ in range(max(1, min(int(times), 50))):
        keyboard.send(keys)
        time.sleep(0.05)
    return f"Stisknuto {keys} ×{times} v okně '{_active_title()}'"


def _plain_number(value: str) -> str:
    """'60 Kč' / '60,- Kč' / '1 250 korun' → číslo, ať ho tabulka započítá do součtu."""
    m = re.fullmatch(r"\s*(-?\d[\d\s]*(?:[.,]\d+)?)\s*(?:,-)?\s*(?:kč|kc|czk|korun\w*|eur|€|\$)?\s*", value, re.I)
    return re.sub(r"\s", "", m.group(1)) if m else value


def _cell(ref: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*([A-Za-z]{1,3})\s*(\d{1,6})\s*", ref)
    if not m:
        raise ValueError(f"'{ref}' není adresa buňky (např. C11).")
    col = 0
    for ch in m.group(1).upper():
        col = col * 26 + (ord(ch) - 64)
    return col, int(m.group(2))


@tool("V TABULCE (Google Tabulky, Excel) přejde na zadanou buňku jen klávesnicí (Ctrl+Home + šipky) a "
      "volitelně do ní zapíše hodnotu. Adresu buňky nejdřív zjisti přes look_at_screen (písmeno sloupce "
      "a číslo řádku, např. první prázdná buňka pod sloupcem 'Výdaje' = C11).",
      {"bunka": {"type": "string", "description": "adresa, např. 'C11'"},
       "hodnota": {"type": "string", "description": "co zapsat (vynech = jen přejít)", "optional": True}})
def spreadsheet_goto(bunka: str, hodnota: str | None = None) -> str:
    if hodnota:
        hodnota = _plain_number(str(hodnota))
    col, row = _cell(bunka)
    time.sleep(0.2)
    _ensure_user_window()
    keyboard.send("esc")                 # opustit případnou editaci buňky
    time.sleep(0.1)
    keyboard.send("ctrl+home")           # A1
    time.sleep(0.15)
    for _ in range(col - 1):
        keyboard.send("right")
        time.sleep(0.02)
    for _ in range(row - 1):
        keyboard.send("down")
        time.sleep(0.02)
    if hodnota is None or hodnota == "":
        return f"Přešel jsem na buňku {bunka.upper()} (neověřeno)."
    time.sleep(0.2)
    _send_unicode(str(hodnota))          # krátká hodnota – psaní je v buňce spolehlivé
    keyboard.send("enter")
    return f"Zapsal jsem {hodnota} do buňky {bunka.upper()} (doporučeno ověřit přes look_at_screen)."


def _col_letters(col: int) -> str:
    s = ""
    while col:
        col, r = divmod(col - 1, 26)
        s = chr(65 + r) + s
    return s


def find_append_cell(tsv: str, header: str) -> tuple[str, int, int, list[str]]:
    """Z TSV celé tabulky najde nadpis a první volnou buňku pod souvislým blokem hodnot.
    Vrací (adresa, sloupec, řádek, dosavadní hodnoty)."""
    from ..voice.listener import normalize

    grid = [line.split("\t") for line in tsv.replace("\r\n", "\n").split("\n")]
    want = normalize(header)
    for r, row in enumerate(grid):
        for c, val in enumerate(row):
            if val.strip() and want and want in normalize(val):
                values, rr = [], r + 1
                while rr < len(grid) and c < len(grid[rr]) and grid[rr][c].strip():
                    values.append(grid[rr][c].strip())
                    rr += 1
                col, row_no = c + 1, rr + 1          # 1-based; rr = první prázdný řádek (0-based)
                return f"{_col_letters(col)}{row_no}", col, row_no, values
    raise LookupError(f"Sloupec s nadpisem '{header}' jsem v tabulce nenašel.")


def _wait_for_window(part: str, timeout: float = 20) -> bool:
    from ..voice.listener import normalize

    want = normalize(part)
    end = time.time() + timeout
    while time.time() < end:
        if want in normalize(_active_title()):
            return True
        time.sleep(0.5)
    return False


@tool("V TABULCE (Google Tabulky, Excel) PŘIPÍŠE hodnotu do sloupce podle jeho NADPISU – na první volný "
      "řádek pod poslední hodnotou (např. 'připiš do sloupce Výdaje 60'). Přesné: data si přečte "
      "zkopírováním tabulky, nic neodhaduje z obrázku. Toto je preferovaný způsob zápisu do tabulky. "
      "soubor = název tabulky (např. 'Rozpočet') – když není otevřená, sama ji otevře z plochy. "
      "datum_sloupec = nadpis sloupce, kam na stejný řádek doplnit dnešní datum (např. 'Datum').",
      {"sloupec": {"type": "string", "description": "nadpis sloupce, např. 'Výdaje'"},
       "hodnota": {"type": "string", "description": "co zapsat, např. '60'"},
       "soubor": {"type": "string", "optional": True},
       "datum_sloupec": {"type": "string", "optional": True}})
def spreadsheet_append(sloupec: str, hodnota: str, soubor: str | None = None,
                       datum_sloupec: str | None = None) -> str:
    import datetime as dt

    from .page import _get_clip, _set_clip

    time.sleep(0.2)
    if soubor:
        from ..voice.listener import normalize
        if normalize(soubor) not in normalize(_active_title()):
            # je už otevřená v nějakém okně? jinak ji otevřít z plochy
            try:
                focus_window(soubor)
            except LookupError:
                from .files import open_file
                open_file(soubor)
            if not _wait_for_window(soubor):
                raise RuntimeError(f"Tabulka '{soubor}' se neotevřela (nebo okno nemá v názvu '{soubor}').")
            time.sleep(4)                         # webová tabulka potřebuje chvíli na načtení
    _ensure_user_window()
    previous = _get_clip()
    _set_clip("")
    keyboard.send("esc")
    time.sleep(0.1)
    keyboard.send("ctrl+home")
    time.sleep(0.1)
    keyboard.send("ctrl+a")
    time.sleep(0.3)
    keyboard.send("ctrl+c")
    tsv = ""
    for _ in range(25):
        time.sleep(0.1)
        tsv = _get_clip() or ""
        if tsv:
            break
    keyboard.send("esc")
    if previous is not None:
        _set_clip(previous)
    if not tsv.strip():
        raise RuntimeError("Nepodařilo se zkopírovat obsah tabulky (je okno tabulky aktivní?).")
    addr, _, row_no, values = find_append_cell(tsv, sloupec)
    hodnota = _plain_number(str(hodnota))
    spreadsheet_goto(addr, hodnota)
    extra = ""
    if datum_sloupec:
        try:
            _, dcol, _, _ = find_append_cell(tsv, datum_sloupec)
            spreadsheet_goto(f"{_col_letters(dcol)}{row_no}", dt.date.today().strftime("%d.%m.%Y"))
            extra = f", datum do {_col_letters(dcol)}{row_no}"
        except LookupError:
            extra = f" (sloupec '{datum_sloupec}' jsem nenašel, datum nevyplněno)"
    last = f", předchozí hodnota {values[-1]}" if values else ""
    return f"Zapsáno {hodnota} do {addr} (sloupec '{sloupec}', {len(values)} hodnot nad ní{last}){extra}."


@tool("Posune (scrolluje) obsah aktivního okna nahoru nebo dolů.",
      {"direction": {"type": "string", "enum": ["up", "down"]},
       "amount": {"type": "integer", "description": "o kolik 'kroků' kolečka (výchozí 5)", "optional": True}})
def scroll(direction: str, amount: int = 5) -> str:
    _ensure_user_window()
    delta = 120 * max(1, min(int(amount), 50)) * (1 if direction == "up" else -1)
    user32.mouse_event(0x0800, 0, 0, delta, 0)  # MOUSEEVENTF_WHEEL
    return f"Posunuto {'nahoru' if direction == 'up' else 'dolů'} o {amount}"


# ---------- okna ----------
def _windows() -> list[tuple[int, str]]:
    found = []

    def cb(hwnd, _):
        if win32gui.IsWindowVisible(hwnd):
            title = win32gui.GetWindowText(hwnd).strip()
            if title and title not in ("Program Manager", "Settings", "Nastavení"):
                found.append((hwnd, title))
        return True

    win32gui.EnumWindows(cb, None)
    return found


def _find(title_part: str) -> tuple[int, str]:
    low = title_part.lower()
    for hwnd, title in _windows():
        if low in title.lower():
            return hwnd, title
    raise LookupError(f"Okno obsahující '{title_part}' jsem nenašel.")


def _focus(hwnd: int) -> None:
    force_foreground(hwnd)


def wait_and_focus(name: str, before: set[int] | None = None, timeout: float = 12) -> str | None:
    """Počká na okno (podle názvu, nebo nové okno, které předtím nebylo) a přepne se do něj."""
    from ..voice.listener import normalize

    want = normalize(name)
    words = [x for x in want.split() if len(x) > 2] or [want]
    end = time.time() + timeout
    while time.time() < end:
        wins = _windows()
        for hwnd, title in wins:
            t = normalize(title)
            if not _is_own(title) and any(x in t for x in words):
                time.sleep(0.6)                      # ať se okno dokreslí
                _focus(hwnd)
                return title
        if before is not None:
            new = [(h, t) for h, t in wins if h not in before and not _is_own(t)]
            if new and time.time() > end - timeout + 3:   # nové okno bez shody názvu – po 3 s ho vezmi
                _focus(new[0][0])
                return new[0][1]
        time.sleep(0.4)
    return None


BROWSERS = ("edge", "chrome", "firefox", "opera", "brave")


@tool("Zavře ZÁLOŽKU v prohlížeči podle názvu stránky (např. 'Facebook', 'YouTube', 'Seznam'). "
      "Weby zavírej tímto, NE close_app (to by zavřelo celý prohlížeč). Funguje na záložku, která je "
      "v některém okně prohlížeče právě zobrazená.",
      {"stranka": {"type": "string", "description": "název webu / část titulku záložky"}})
def close_tab(stranka: str) -> str:
    from ..voice.listener import normalize

    want = normalize(stranka)
    browser_wins = [(h, t) for h, t in _windows() if any(b in t.lower() for b in BROWSERS)]
    for hwnd, title in browser_wins:
        if want in normalize(title):
            force_foreground(hwnd)
            time.sleep(0.3)
            keyboard.send("ctrl+w")
            if "youtube" in title.lower():
                from .. import events
                events.music_until = 0.0              # hudba skončila – zase lze navazovat bez oslovení
            return f"Zavřel jsem záložku: {title}"
    if browser_wins:
        open_tabs = "; ".join(t for _, t in browser_wins)[:200]
        raise LookupError(f"Záložka '{stranka}' není v žádném okně prohlížeče zobrazená. Okna prohlížeče: {open_tabs}")
    raise LookupError("Žádný prohlížeč není otevřený.")


@tool("Vypíše otevřená okna (názvy).")
def list_windows() -> list[str]:
    return [t for _, t in _windows()][:40]


@tool("Přepne na okno podle části názvu (např. 'Edge', 'Outlook', 'YouTube', 'Word').",
      {"title": {"type": "string"}})
def focus_window(title: str) -> str:
    hwnd, full = _find(title)
    _focus(hwnd)
    return f"Aktivní okno: {full}"


@tool("Minimalizuje, maximalizuje nebo obnoví okno (bez 'title' = aktivní okno), "
      "nebo zobrazí plochu (show_desktop).",
      {"action": {"type": "string", "enum": ["minimize", "maximize", "restore", "show_desktop"]},
       "title": {"type": "string", "optional": True}})
def window_action(action: str, title: str | None = None) -> str:
    if action == "show_desktop":
        keyboard.send("windows+d")
        return "Zobrazena plocha."
    hwnd, full = _find(title) if title else (win32gui.GetForegroundWindow(), _active_title())
    cmd = {"minimize": win32con.SW_MINIMIZE, "maximize": win32con.SW_MAXIMIZE,
           "restore": win32con.SW_RESTORE}[action]
    win32gui.ShowWindow(hwnd, cmd)
    return f"{action}: {full}"
