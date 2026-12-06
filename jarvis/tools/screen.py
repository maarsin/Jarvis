"""Jarvis se podívá na obrazovku."""
from __future__ import annotations

import win32gui
from PIL import ImageGrab

from .. import vision
from . import tool
from . import windows_ctl


def _grab(scope: str):
    if scope == "window":
        hwnd = win32gui.GetForegroundWindow()
        if windows_ctl._is_own(win32gui.GetWindowText(hwnd)) and windows_ctl._last_user_hwnd:
            hwnd = windows_ctl._last_user_hwnd
        if hwnd and win32gui.IsWindow(hwnd) and not win32gui.IsIconic(hwnd):
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            if right - left > 50 and bottom - top > 50:
                return ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True), \
                    win32gui.GetWindowText(hwnd)
    return ImageGrab.grab(), "celá obrazovka"


@tool("Podívá se na obrazovku uživatele (snímek) a odpoví na otázku: co tam je, vysvětlí chybovou "
      "hlášku, popíše obrázek/video, poradí kam kliknout. Na 'co je na obrazovce' VOLEJ HNED, bez "
      "doptávání. Pro ČLÁNKY v prohlížeči raději get_page_text (shrnutí) nebo read_page_aloud (číst "
      "celé nahlas); look_at_screen jen když tyto selžou. scope='window' = okno, kde uživatel pracuje.",
      {"question": {"type": "string", "description": "co chce uživatel vědět, např. 'Co znamená ta chyba?'"},
       "scope": {"type": "string", "enum": ["screen", "window"], "optional": True}})
def look_at_screen(question: str, scope: str = "screen") -> dict:
    img, what = _grab(scope)
    return {"snimek": what, "co_vidim": vision.describe(img, question)}
