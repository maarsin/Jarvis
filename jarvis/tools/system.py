"""Hlasitost, média, stav systému, napájení, PowerShell."""
from __future__ import annotations

import ctypes
import datetime as dt
import re
import subprocess
import time

import psutil

from . import tool

_user32 = ctypes.windll.user32
VK = {"mute": 0xAD, "vol_down": 0xAE, "vol_up": 0xAF,
      "next": 0xB0, "previous": 0xB1, "play_pause": 0xB3, "stop": 0xB2}


def _press(vk: int, times: int = 1) -> None:
    for _ in range(times):
        _user32.keybd_event(vk, 0, 0, 0)
        _user32.keybd_event(vk, 0, 2, 0)  # KEYEVENTF_KEYUP
        time.sleep(0.01)


def _endpoint():
    """Hlavní hlasitost výchozího výstupu (pycaw) – zná skutečný stav, ne naslepo mačkané klávesy."""
    import comtypes
    from pycaw.pycaw import AudioUtilities

    comtypes.CoInitialize()
    dev = AudioUtilities.GetSpeakers()
    vol = getattr(dev, "EndpointVolume", None)
    if vol is None:                                    # starší pycaw
        from ctypes import POINTER, cast

        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import IAudioEndpointVolume
        vol = cast(dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None), POINTER(IAudioEndpointVolume))
    return vol


MEDIA_APPS = ("msedge.exe", "chrome.exe", "firefox.exe", "opera.exe", "brave.exe", "spotify.exe", "vlc.exe")


def _unmute_media_apps() -> list[str]:
    """Zruší ztlumení prohlížečů / přehrávačů v mixéru Windows (ne např. her)."""
    from pycaw.pycaw import AudioUtilities

    fixed = []
    for s in AudioUtilities.GetAllSessions():
        try:
            name = s.Process.name().lower() if s.Process else ""
            if name in MEDIA_APPS and s.SimpleAudioVolume.GetMute():
                s.SimpleAudioVolume.SetMute(0, None)
                fixed.append(name)
        except Exception:  # noqa: BLE001
            pass
    return fixed


def _status(vol) -> str:
    return f"hlasitost {round(vol.GetMasterVolumeLevelScalar() * 100)} %" + (", ZTLUMENO" if vol.GetMute() else "")


@tool("Nastaví hlasitost systému přesně na úroveň 0–100 (a zruší ztlumení).",
      {"level": {"type": "integer", "minimum": 0, "maximum": 100}})
def set_volume(level: int) -> str:
    vol = _endpoint()
    vol.SetMasterVolumeLevelScalar(max(0, min(100, int(level))) / 100, None)
    vol.SetMute(0, None)
    return "Nastaveno: " + _status(vol)


@tool("Změní hlasitost: 'up' = zesílit ('zesil', 'hlasitěji', 'přidej'), 'down' = zeslabit ('ztiš', "
      "'potišeji'), 'mute' = úplně ztlumit ('ztlum zvuk', 'vypni zvuk'), 'unmute' = zrušit ztlumení ('zapni "
      "zvuk', 'nic neslyším', 'zvuk nejde' – opraví i ztlumený prohlížeč v mixéru). Zesílení NIKDY neřeš přes mute.",
      {"action": {"type": "string", "enum": ["up", "down", "mute", "unmute"]},
       "amount": {"type": "integer", "description": "o kolik procent (výchozí 10)", "optional": True}})
def change_volume(action: str, amount: int = 10) -> str:
    vol = _endpoint()
    if action == "mute":
        # Pojistka: ztlumit jen na jasný pokyn – hlasový model si "zesil" občas splete se "ztlum"
        from .. import events
        from ..voice.listener import normalize
        said = normalize(events.last_user_text or "")
        if said and not re.search(r"ztlum|vypni\s+(ten\s+|mi\s+)?zvuk|mute|ticho|bez\s+zvuku|umlc", said):
            raise ValueError(f"Nejsem si jistý pokynem ('{events.last_user_text}'). NEztlumil jsem. "
                             "Zeptej se uživatele, jestli chce zesílit, zeslabit, nebo úplně ztlumit.")
        vol.SetMute(1, None)
        return "Zvuk ztlumen."
    if action == "unmute":
        vol.SetMute(0, None)
        fixed = _unmute_media_apps()
        return "Zvuk zapnut: " + _status(vol) + (f"; v mixéru odtlumeno: {', '.join(fixed)}" if fixed else "")
    cur = vol.GetMasterVolumeLevelScalar()
    step = max(1, int(amount)) / 100 * (1 if action == "up" else -1)
    vol.SetMasterVolumeLevelScalar(max(0.0, min(1.0, cur + step)), None)
    if action == "up":
        vol.SetMute(0, None)                           # zesílení vždy i odtlumí
    return _status(vol)


@tool("Zjistí stav zvuku: hlasitost, ztlumení a ztlumené aplikace v mixéru (když uživatel říká, že nic neslyší).")
def audio_status() -> dict:
    from pycaw.pycaw import AudioUtilities

    vol = _endpoint()
    muted_apps = []
    for s in AudioUtilities.GetAllSessions():
        try:
            if s.Process and s.SimpleAudioVolume.GetMute():
                muted_apps.append(s.Process.name())
        except Exception:  # noqa: BLE001
            pass
    return {"hlasitost": round(vol.GetMasterVolumeLevelScalar() * 100), "ztlumeno": bool(vol.GetMute()),
            "ztlumene_aplikace": muted_apps}


@tool("Ovládání přehrávání médií (Spotify, YouTube…).",
      {"action": {"type": "string", "enum": ["play_pause", "next", "previous", "stop"]}})
def media_control(action: str) -> str:
    _press(VK[action])
    if action == "stop":
        from .. import events
        events.music_until = 0.0
    return f"Média: {action}"


@tool("Vrátí aktuální datum a čas.")
def get_datetime() -> str:
    days = ["pondělí", "úterý", "středa", "čtvrtek", "pátek", "sobota", "neděle"]
    now = dt.datetime.now()
    return f"{days[now.weekday()]} {now:%d.%m.%Y %H:%M}"


@tool("Vrátí stav počítače: CPU, RAM, disk, baterie.")
def system_status() -> dict:
    vm = psutil.virtual_memory()
    disk = psutil.disk_usage("C:\\")
    bat = psutil.sensors_battery()
    return {
        "cpu_percent": psutil.cpu_percent(interval=0.5),
        "ram_used_percent": vm.percent,
        "ram_total_gb": round(vm.total / 1e9, 1),
        "disk_c_free_gb": round(disk.free / 1e9, 1),
        "battery": None if bat is None else {"percent": bat.percent, "plugged_in": bat.power_plugged},
    }


@tool("Zamkne počítač (obrazovka uzamčení).")
def lock_pc() -> str:
    _user32.LockWorkStation()
    return "Počítač zamčen."


@tool("Vypne, restartuje nebo uspí počítač.",
      {"action": {"type": "string", "enum": ["shutdown", "restart", "sleep"]}},
      dangerous=True)
def power(action: str) -> str:
    if action == "shutdown":
        subprocess.run(["shutdown", "/s", "/t", "5"])
    elif action == "restart":
        subprocess.run(["shutdown", "/r", "/t", "5"])
    else:
        subprocess.run(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
    return f"Provádím: {action}"


@tool("Spustí příkaz v PowerShellu a vrátí výstup. Použij jen když jiný nástroj nestačí.",
      {"command": {"type": "string"}},
      dangerous=True)
def run_powershell(command: str) -> dict:
    p = subprocess.run(["powershell", "-NoProfile", "-Command",
                        "[Console]::OutputEncoding = [Text.Encoding]::UTF8; " + command],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    return {"exit_code": p.returncode,
            "stdout": p.stdout[-4000:], "stderr": p.stderr[-2000:]}
