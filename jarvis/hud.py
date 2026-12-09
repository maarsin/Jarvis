"""HUD – řídicí centrum Jarvise.

Rozvržení: vlevo stav systému + telemetrie, uprostřed koule z částic + rozhovor, vpravo počasí,
dnešek, ekvalizér hlasu a diagnostika, dole kredit a přepínače režimů/hlasů.
Hlasová smyčka běží ve vlákně na pozadí a posílá události (jarvis.events); Qt signál je
bezpečně přenese do hlavního vlákna.
"""
from __future__ import annotations

import datetime as dt
import html
import math
import os
import random
import re
import socket
import subprocess
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QIcon, QKeySequence, QLinearGradient, QPainter, QPainterPath,
                           QPen, QRadialGradient, QShortcut, QTextCharFormat, QTextCursor)
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSizePolicy, QTextBrowser, QVBoxLayout, QWidget)

from . import events
from .config import ROOT

MONO = "'Cascadia Mono', 'Consolas', monospace"
CYAN = QColor(80, 220, 255)
STATE_COLORS = {
    "starting": QColor(120, 140, 160),
    "idle": QColor(70, 200, 230),
    "listening": QColor(80, 225, 255),
    "thinking": QColor(255, 185, 70),
    "speaking": QColor(150, 255, 230),
    "confirm": QColor(255, 120, 60),
    "error": QColor(255, 70, 70),
    "muted": QColor(70, 85, 100),
}
STATE_TEXT = {
    "starting": "STARTUJI…", "idle": "PŘIPRAVEN", "listening": "POSLOUCHÁM",
    "thinking": "PŘEMÝŠLÍM…", "speaking": "MLUVÍM", "confirm": "ČEKÁM NA POTVRZENÍ", "error": "CHYBA",
}

FONT_SCALE = 1.0   # nastaví HUD podle config.yaml (hud.font_scale)


def sc(css: str) -> str:
    """Zvětší všechny velikosti písma 'NNpx' podle FONT_SCALE."""
    return re.sub(r"font-size:\s*(\d+)px",
                  lambda m: f"font-size:{round(int(m.group(1)) * FONT_SCALE)}px", css)


STYLE = f"""
QWidget#root {{ background: #050a10; }}
QLabel {{ color: #9fdcff; font-family: 'Segoe UI'; }}
QFrame#panel {{ background: rgba(12, 30, 46, 170); border: 1px solid #16405a; border-radius: 6px; }}
QLabel#ptitle {{ color: #3fd0e8; font-family: {MONO}; font-size: 11px; letter-spacing: 3px; font-weight: 600; }}
QLabel#title {{ color: #5fe8ff; font-family: {MONO}; font-size: 26px; font-weight: 700; letter-spacing: 6px; }}
QLabel#subtitle {{ color: #3f7f99; font-family: {MONO}; font-size: 10px; letter-spacing: 2px; }}
QLabel#clock {{ color: #e6fbff; font-family: {MONO}; font-size: 30px; font-weight: 600; }}
QLabel#date {{ color: #4f8fa8; font-family: {MONO}; font-size: 11px; letter-spacing: 1px; }}
QLabel#chip {{ color: #6ff0c8; font-family: {MONO}; font-size: 10px; border: 1px solid #1f6a5a;
               border-radius: 3px; padding: 2px 6px; background: rgba(20, 70, 60, 90); }}
QLabel#state {{ color: #ffcf6a; font-family: {MONO}; font-size: 12px; letter-spacing: 3px; }}
QLabel#timing {{ color: #3f6478; font-family: {MONO}; font-size: 10px; }}
QTextBrowser {{ background: transparent; border: none; color: #d8f1ff; font-family: 'Segoe UI';
                font-size: 14px; }}
QTextBrowser#telemetry {{ font-family: {MONO}; font-size: 11px; color: #7fb8cc; }}
QLineEdit {{ background: #081622; border: 1px solid #1f5470; border-radius: 4px; color: #e6f7ff;
             padding: 8px; font-size: 14px; font-family: {MONO}; }}
QPushButton {{ background: #0b1d2b; color: #8fd8f0; border: 1px solid #1f5470; border-radius: 4px;
               padding: 6px 12px; font-family: {MONO}; font-size: 12px; }}
QPushButton:hover {{ background: #12324a; border-color: #3fd0e8; }}
QPushButton[active="true"] {{ background: #0f5a72; color: white; border-color: #5fe8ff; }}
QPushButton#gear {{ color: #5fe8ff; font-family: 'Segoe UI Symbol'; background: rgba(15, 60, 85, 120); border: 1px solid #3fd0e8;
                   font-size: 22px; padding: 0px 10px; }}
QPushButton#gear:hover {{ color: #d8f8ff; background: rgba(20, 95, 125, 170); border-color: #9fefff; }}
QPushButton#stop {{ background: #4a220f; color: #ffd9c2; border-color: #ff7a3c; }}
QPushButton#stop:disabled {{ background: #0a1620; color: #2c4656; border-color: #16303e; }}
QPushButton#yes {{ background: #145a32; color: white; font-size: 15px; padding: 9px 24px; }}
QPushButton#no  {{ background: #6b1d1d; color: white; font-size: 15px; padding: 9px 24px; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #1f5470; border-radius: 4px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: #3fd0e8; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QFrame#confirm {{ background: rgba(80, 35, 15, 220); border: 2px solid #ff7a3c; border-radius: 6px; }}
QLabel#confirmText {{ color: #ffe3d2; font-size: 14px; }}
"""


class Bridge(QObject):
    event = Signal(str, dict)


def _blend(c: QColor, want: QColor, k: float = 0.1) -> QColor:
    return QColor(int(c.red() + (want.red() - c.red()) * k),
                  int(c.green() + (want.green() - c.green()) * k),
                  int(c.blue() + (want.blue() - c.blue()) * k))


# ---------------------------------------------------------------- koule z částic
class Orb(QWidget):
    """Rotující koule z částic; pulzuje podle hlasu a barvou ukazuje stav."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(230, 230)
        self.state = "starting"
        self.speed = 1.0
        self.level = 0.0
        self.target = 0.0
        self.angle = 0.0
        self.t0 = time.time()
        self.color = QColor(STATE_COLORS["starting"])
        # body rovnoměrně po kouli (Fibonacciho spirála)
        n = 420
        golden = math.pi * (3 - math.sqrt(5))
        self.points = []
        for i in range(n):
            y = 1 - (i / (n - 1)) * 2
            r = math.sqrt(1 - y * y)
            th = golden * i
            self.points.append((math.cos(th) * r, y, math.sin(th) * r, random.random() * 6.28))
        timer = QTimer(self)
        timer.timeout.connect(self._tick)
        timer.start(16)

    def set_state(self, s: str):
        self.state = s

    def set_level(self, v: float):
        self.target = max(0.0, min(1.0, v))

    def _tick(self):
        if self.state == "thinking":
            self.target = 0.25 + 0.12 * math.sin((time.time() - self.t0) * 4)
        elif self.state not in ("listening", "speaking"):
            self.target *= 0.92
        self.level += (self.target - self.level) * 0.2
        spd = {"thinking": 1.6, "speaking": 0.7, "confirm": 0.9}.get(self.state, 0.3) * self.speed
        self.angle = (self.angle + spd * 0.01) % (2 * math.pi)
        self.color = _blend(self.color, STATE_COLORS.get(self.state, CYAN))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        R = min(w, h) / 2 * 0.86
        cx, cy = w / 2, h / 2
        col, lv = self.color, self.level
        t = time.time() - self.t0

        # vnější prstence s mezerami
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(col.red(), col.green(), col.blue(), 120), max(1.0, R * 0.012)))
        rect = QRectF(cx - R, cy - R, 2 * R, 2 * R)
        for i in range(2):
            p.drawArc(rect, int((self.angle * 57.3 + i * 180 + 20) * 16), 140 * 16)
        p.setPen(QPen(QColor(col.red(), col.green(), col.blue(), 60), max(1.0, R * 0.006)))
        r2 = R * 0.93
        p.drawEllipse(QPointF(cx, cy), r2, r2)

        # záře
        g = QRadialGradient(QPointF(cx, cy), R * 0.75)
        g.setColorAt(0.0, QColor(col.red(), col.green(), col.blue(), int(40 + 90 * lv)))
        g.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawEllipse(QPointF(cx, cy), R * 0.75, R * 0.75)

        # částice
        rs = R * (0.52 + 0.08 * lv)
        ca, sa = math.cos(self.angle), math.sin(self.angle)
        tilt = 0.35
        ct, st_ = math.cos(tilt), math.sin(tilt)
        for x, y, z, ph in self.points:
            # rotace kolem osy Y, pak náklon kolem X
            x1, z1 = x * ca + z * sa, -x * sa + z * ca
            y1, z2 = y * ct - z1 * st_, y * st_ + z1 * ct
            jitter = 1 + 0.06 * lv * math.sin(t * 9 + ph)
            px, py = cx + x1 * rs * jitter, cy + y1 * rs * jitter
            depth = (z2 + 1) / 2                      # 0 vzadu … 1 vpředu
            a = int(40 + 200 * depth)
            size = max(0.8, R * (0.006 + 0.012 * depth))
            p.setBrush(QColor(col.red(), col.green(), col.blue(), a))
            p.drawEllipse(QPointF(px, py), size, size)

        # jádro
        core = R * (0.10 + 0.05 * lv)
        cg = QRadialGradient(QPointF(cx, cy), core * 2)
        cg.setColorAt(0.0, QColor(255, 255, 255, 230))
        cg.setColorAt(0.4, QColor(col.red(), col.green(), col.blue(), 160))
        cg.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
        p.setBrush(cg)
        p.drawEllipse(QPointF(cx, cy), core * 2, core * 2)


# ---------------------------------------------------------------- ekvalizér
class Equalizer(QWidget):
    """Sloupcový ekvalizér: kmitá podle Jarvisova hlasu (výstup) i tvého hlasu (mikrofon)."""

    def __init__(self, bars: int = 34):
        super().__init__()
        self.setMinimumHeight(50)
        self.n = bars
        self.vals = [0.0] * bars
        self.level_out = 0.0
        self.level_in = 0.0
        self.last_out = 0.0
        self.speaking = False
        self.phase = [random.random() * 6.28 for _ in range(bars)]
        timer = QTimer(self)
        timer.timeout.connect(self._tick)
        timer.start(33)

    def set_out(self, v: float):
        self.level_out = v
        self.last_out = time.time()

    def set_in(self, v: float):
        self.level_in = v

    def _tick(self):
        t = time.time()
        out = self.level_out
        if self.speaking and t - self.last_out > 0.35:   # hlasový model bez úrovní → živá animace
            out = 0.45 + 0.3 * abs(math.sin(t * 6.3))
        if not self.speaking and t - self.last_out > 0.3:
            out = 0.0
        lvl = max(out, self.level_in * 0.8)
        for i in range(self.n):
            shape = 0.55 + 0.45 * math.sin(i / self.n * math.pi)          # vyšší uprostřed
            wobble = 0.5 + 0.5 * math.sin(t * (7 + i % 5) + self.phase[i])
            want = lvl * shape * (0.35 + 0.65 * wobble)
            self.vals[i] += (want - self.vals[i]) * (0.5 if want > self.vals[i] else 0.18)
        self.level_in *= 0.85
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        gap = 3
        bw = (w - gap * (self.n - 1)) / self.n
        for i, v in enumerate(self.vals):
            bh = max(2.0, v * (h - 4))
            x = i * (bw + gap)
            grad = QLinearGradient(0, h, 0, h - bh)
            grad.setColorAt(0, QColor(30, 160, 150))
            grad.setColorAt(1, QColor(120, 255, 220))
            p.setPen(Qt.NoPen)
            p.setBrush(grad)
            p.drawRoundedRect(QRectF(x, (h - bh) / 2, bw, bh), 1.5, 1.5)


# ---------------------------------------------------------------- pomocné widgety
def panel(title: str) -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("panel")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(12, 9, 12, 10)
    lay.setSpacing(5)
    t = QLabel(title.upper())
    t.setObjectName("ptitle")
    lay.addWidget(t)
    return f, lay


class Bar(QWidget):
    """Jeden řádek 'stavu systému': popisek, ukazatel, hodnota."""

    def __init__(self, label: str):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.lbl = QLabel(label)
        self.lbl.setStyleSheet(sc(f"color:#6fb0c8; font-family:{MONO}; font-size:11px;"))
        self.lbl.setFixedWidth(int(70 * FONT_SCALE))
        self.track = QFrame()
        self.track.setFixedHeight(6)
        self.track.setStyleSheet("background:#0f2a3a; border-radius:3px;")
        self.fill = QFrame(self.track)
        self.fill.setStyleSheet("background:#3fe0d0; border-radius:3px;")
        self.val = QLabel("—")
        self.val.setStyleSheet(sc(f"color:#d8f8ff; font-family:{MONO}; font-size:11px;"))
        self.val.setFixedWidth(int(62 * FONT_SCALE))
        self.val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lay.addWidget(self.lbl)
        lay.addWidget(self.track, 1)
        lay.addWidget(self.val)
        self.frac = 0.0

    def set(self, frac: float, text: str, warn: bool = False):
        self.frac = max(0.0, min(1.0, frac))
        self.val.setText(text)
        color = "#ff9a4a" if warn else "#3fe0d0"
        self.fill.setStyleSheet(f"background:{color}; border-radius:3px;")
        self._resize()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._resize()

    def _resize(self):
        self.fill.setGeometry(0, 0, int(self.track.width() * self.frac), 6)


def chip(text: str) -> QLabel:
    c = QLabel(text)
    c.setObjectName("chip")
    return c


# ---------------------------------------------------------------- hlavní okno
class HUD(QWidget):
    def __init__(self, cfg: dict):
        super().__init__()
        global FONT_SCALE
        hud_cfg = cfg.get("hud") or {}
        FONT_SCALE = float(hud_cfg.get("font_scale", 1.3))
        self.cfg = cfg
        self.compact = False
        self.today_events: list[dict] = []
        self.diag: dict[str, tuple[str, str]] = {}
        self.ai_seconds = 0.0
        self.setObjectName("root")
        self.setWindowTitle("JARVIS – řídicí centrum")
        icon = ROOT / "jarvis.ico"
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))
        self.setStyleSheet(sc(STYLE))
        self.resize(1400, 860)

        self.bridge = Bridge()
        self.bridge.event.connect(self.on_event)
        events.subscribe(lambda k, d: self.bridge.event.emit(k, d))

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)

        # ===== horní lišta
        top = QHBoxLayout()
        tbox = QVBoxLayout()
        tbox.setSpacing(0)
        title = QLabel("J.A.R.V.I.S.")
        title.setObjectName("title")
        sub = QLabel("JUST A RATHER VERY INTELLIGENT SYSTEM")
        sub.setObjectName("subtitle")
        tbox.addWidget(title)
        tbox.addWidget(sub)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        self.chip_state = chip("● STARTUJI")
        self.chip_mode = chip("REŽIM: —")
        self.chip_voice = chip("HLAS: —")
        self.chip_mic = chip("MIC: —")
        for c in (self.chip_state, self.chip_mode, self.chip_voice, self.chip_mic):
            chips.addWidget(c)
        chips.addStretch()
        tbox.addSpacing(6)
        tbox.addLayout(chips)
        top.addLayout(tbox)
        top.addStretch()
        cbox = QVBoxLayout()
        cbox.setSpacing(0)
        self.clock = QLabel("--:--")
        self.clock.setObjectName("clock")
        self.clock.setAlignment(Qt.AlignRight)
        self.date = QLabel("")
        self.date.setObjectName("date")
        self.date.setAlignment(Qt.AlignRight)
        cbox.addWidget(self.clock)
        cbox.addWidget(self.date)
        top.addLayout(cbox)
        self.top_w = QWidget()
        self.top_w.setLayout(top)
        root.addWidget(self.top_w)

        # ===== tři sloupce
        cols = QHBoxLayout()
        cols.setSpacing(12)

        # --- vlevo: stav systému + telemetrie
        left = QVBoxLayout()
        left.setSpacing(10)
        vit, vlay = panel("Stav systému")
        self.bar_cpu = Bar("CPU")
        self.bar_ram = Bar("RAM")
        self.bar_gpu = Bar("GPU")
        self.bar_vram = Bar("VRAM")
        self.bar_credit = Bar("KREDIT")
        self.bar_ai = Bar("ODEZVA AI")
        for b in (self.bar_cpu, self.bar_ram, self.bar_gpu, self.bar_vram, self.bar_credit, self.bar_ai):
            vlay.addWidget(b)
        left.addWidget(vit)
        tel, tlay = panel("Telemetrie")
        self.telemetry = QTextBrowser()
        self.telemetry.setObjectName("telemetry")
        tlay.addWidget(self.telemetry)
        left.addWidget(tel, 1)
        lw = QWidget()
        lw.setLayout(left)
        lw.setFixedWidth(int(330 * min(FONT_SCALE, 1.4) ** 0.5))

        # --- uprostřed: koule + rozhovor + ovládání
        center = QVBoxLayout()
        center.setSpacing(6)
        self.orb = Orb()
        self.orb.speed = float(hud_cfg.get("reactor_speed", 1.0))
        self.state_lbl = QLabel(STATE_TEXT["starting"])
        self.state_lbl.setObjectName("state")
        self.state_lbl.setAlignment(Qt.AlignCenter)
        self.timing_lbl = QLabel("")
        self.timing_lbl.setObjectName("timing")
        self.timing_lbl.setAlignment(Qt.AlignCenter)
        self.timing_lbl.setWordWrap(True)
        self.log = QTextBrowser()
        self.log.setMinimumHeight(140)
        self.log.setOpenExternalLinks(True)          # klik na odkaz → otevře se v prohlížeči
        self.last_lbl = QLabel("")
        self.last_lbl.setWordWrap(True)
        self.last_lbl.setAlignment(Qt.AlignCenter)
        self.last_lbl.setStyleSheet(sc("color:#d8f1ff; font-size:12px;"))
        self.last_lbl.hide()

        # potvrzení
        self.confirm = QFrame()
        self.confirm.setObjectName("confirm")
        cl = QVBoxLayout(self.confirm)
        self.confirm_text = QLabel("")
        self.confirm_text.setObjectName("confirmText")
        self.confirm_text.setWordWrap(True)
        yes = QPushButton("✔  ANO")
        yes.setObjectName("yes")
        no = QPushButton("✖  NE")
        no.setObjectName("no")
        yes.clicked.connect(lambda: self.answer(True))
        no.clicked.connect(lambda: self.answer(False))
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(yes)
        row.addWidget(no)
        row.addStretch()
        cl.addWidget(self.confirm_text)
        cl.addLayout(row)
        self.confirm.hide()

        self.input = QLineEdit()
        self.input.setPlaceholderText("NAPIŠ PŘÍKAZ…  (nebo oslov „Jarvisi“)")
        self.input.returnPressed.connect(self.send_typed)
        self.input.installEventFilter(self)          # Ctrl+V obrázku = přiložit
        self.input.textEdited.connect(self._paths_to_attachments)   # i pravé tlačítko → Vložit
        self.input.setContextMenuPolicy(Qt.CustomContextMenu)
        self.input.customContextMenuRequested.connect(self._input_menu)
        self.send_btn = QPushButton("ODESLAT")
        self.send_btn.clicked.connect(self.send_typed)
        self.attach_btn = QPushButton("＋")
        self.attach_btn.setToolTip("Přiložit soubor nebo fotku (můžeš ho sem i přetáhnout, obrázek vložit Ctrl+V)")
        self.attach_btn.clicked.connect(self.pick_files)
        in_row = QHBoxLayout()
        in_row.addWidget(self.attach_btn)
        in_row.addWidget(self.input, 1)
        in_row.addWidget(self.send_btn)
        # řádek s přiloženými soubory (skrytý, dokud nic není přiložené)
        self.att_lbl = QLabel("")
        self.att_lbl.setTextFormat(Qt.RichText)
        self.att_lbl.setStyleSheet(sc(f"color:#9fdcff; font-family:{MONO}; font-size:11px;"))
        self.att_clear = QPushButton("✕")
        self.att_clear.setToolTip("Zrušit přílohy")
        self.att_clear.setFixedWidth(34)
        self.att_clear.clicked.connect(self.clear_attachments)
        self.att_row_w = QWidget()
        att_row = QHBoxLayout(self.att_row_w)
        att_row.setContentsMargins(0, 0, 0, 0)
        att_row.addWidget(self.att_lbl, 1)
        att_row.addWidget(self.att_clear)
        self.att_row_w.hide()
        self.setAcceptDrops(True)
        # Ctrl+V kdekoli v okně (v políčku příkazu to řeší eventFilter, ať jde vložit i text)
        paste = QShortcut(QKeySequence.Paste, self)
        paste.activated.connect(self.paste_clipboard)

        btn_row = QHBoxLayout()
        brief = QPushButton("▶  RANNÍ BRIEFING")
        brief.clicked.connect(lambda: events.typed.put("briefing"))
        self.brief_btn = brief
        self.stop_btn = QPushButton("■  PŘERUŠIT (ESC)")
        self.stop_btn.setObjectName("stop")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_speaking)
        self.compact_btn = QPushButton("⤡  DO ROHU")
        self.compact_btn.clicked.connect(self.toggle_compact)
        self.mic_btn = QPushButton("●  MIKROFON ZAP")
        self.mic_btn.setToolTip("Vypne/zapne poslouchání (Ctrl+M)")
        self.mic_btn.clicked.connect(self.toggle_mic)
        self.settings_btn = QPushButton("⚙︎")   # ︎ = textová (obarvitelná) podoba, ne emoji
        self.settings_btn.setObjectName("gear")
        self.settings_btn.setToolTip("Nastavení – jméno, město, Outlook, klíče, mikrofon")
        from PySide6.QtWidgets import QGraphicsDropShadowEffect
        glow = QGraphicsDropShadowEffect(self.settings_btn)      # tyrkysová záře jako reaktor
        glow.setColor(QColor(95, 232, 255, 200))
        glow.setBlurRadius(18)
        glow.setOffset(0, 0)
        self.settings_btn.setGraphicsEffect(glow)
        self.settings_btn.clicked.connect(lambda: self.open_settings())
        btn_row.addStretch()
        for b in (brief, self.mic_btn, self.stop_btn, self.compact_btn, self.settings_btn):
            btn_row.addWidget(b)
        btn_row.addStretch()
        esc = QShortcut(QKeySequence(Qt.Key_Escape), self)
        esc.setContext(Qt.ApplicationShortcut)
        esc.activated.connect(self.stop_speaking)
        ctrl_m = QShortcut(QKeySequence("Ctrl+M"), self)
        ctrl_m.setContext(Qt.ApplicationShortcut)
        ctrl_m.activated.connect(self.toggle_mic)

        center.addWidget(self.orb, 3)
        center.addWidget(self.state_lbl)
        center.addWidget(self.timing_lbl)
        center.addWidget(self.last_lbl)
        center.addWidget(self.log, 2)
        center.addWidget(self.confirm)
        center.addWidget(self.att_row_w)
        center.addLayout(in_row)
        center.addLayout(btn_row)
        cw = QWidget()
        cw.setLayout(center)

        # --- vpravo: počasí, dnes, ekvalizér, diagnostika
        right = QVBoxLayout()
        right.setSpacing(10)
        wpanel, wlay = panel("Počasí")
        self.v_weather = QLabel("…")
        self.v_weather.setStyleSheet(sc("color:#e6f7ff; font-size:15px; font-weight:600;"))
        self.s_weather = QLabel("")
        self.s_weather.setStyleSheet(sc("color:#6f9bb3; font-size:11px;"))
        self.s_weather.setWordWrap(True)
        wlay.addWidget(self.v_weather)
        wlay.addWidget(self.s_weather)
        self.hour_cols: list[tuple[QLabel, QLabel, QLabel, QLabel]] = []
        hours = QHBoxLayout()
        hours.setSpacing(2)
        for _ in range(5):
            col = QVBoxLayout()
            col.setSpacing(0)
            labels = (QLabel(""), QLabel(""), QLabel(""), QLabel(""))
            css = ["color:#7fb0c4; font-size:10px;", "font-size:16px;",
                   "color:#e6f7ff; font-size:12px; font-weight:600;", "color:#5f8ba3; font-size:9px;"]
            for lbl, c in zip(labels, css):
                lbl.setAlignment(Qt.AlignCenter)
                lbl.setStyleSheet(sc(c))
                col.addWidget(lbl)
            hours.addLayout(col)
            self.hour_cols.append(labels)
        wlay.addLayout(hours)
        right.addWidget(wpanel)

        # kurz EUR/CZK – nízký pruh na jeden řádek (ať se okno neprotáhne)
        fxpanel = QFrame()
        fxpanel.setObjectName("panel")
        fxlay = QHBoxLayout(fxpanel)
        fxlay.setContentsMargins(12, 7, 12, 7)
        fxlay.setSpacing(8)
        fxt = QLabel("EUR / CZK")
        fxt.setObjectName("ptitle")
        self.v_fx = QLabel("…")
        self.v_fx.setStyleSheet(sc("color:#e6f7ff; font-size:15px; font-weight:600;"))
        self.s_fx = QLabel("")
        self.s_fx.setStyleSheet(sc("color:#6f9bb3; font-size:11px;"))
        fxlay.addWidget(fxt)
        fxlay.addStretch()
        fxlay.addWidget(self.v_fx)
        fxlay.addWidget(self.s_fx)
        right.addWidget(fxpanel)

        dpanel, dlay = panel("Dnes")
        self.v_rem = QLabel("…")
        self.v_rem.setStyleSheet(sc("color:#e6f7ff; font-size:15px; font-weight:600;"))
        self.v_rem.setWordWrap(True)
        self.s_rem = QLabel("")
        self.s_rem.setStyleSheet(sc("color:#8fb8cc; font-size:12px;"))
        self.s_rem.setWordWrap(True)
        dlay.addWidget(self.v_rem)
        dlay.addWidget(self.s_rem)
        right.addWidget(dpanel)

        apanel, alay = panel("Audio I/O")
        self.eq = Equalizer()
        alay.addWidget(self.eq)
        right.addWidget(apanel)

        gpanel, glay = panel("Diagnostika")
        self.diag_lbl = QLabel("")
        self.diag_lbl.setTextFormat(Qt.RichText)
        self.diag_lbl.setStyleSheet(sc(f"font-family:{MONO}; font-size:11px;"))
        glay.addWidget(self.diag_lbl)
        glay.addStretch()
        right.addWidget(gpanel, 1)
        rw = QWidget()
        rw.setLayout(right)
        rw.setFixedWidth(int(330 * min(FONT_SCALE, 1.4) ** 0.5))

        cols.addWidget(lw)
        cols.addWidget(cw, 1)
        cols.addWidget(rw)
        root.addLayout(cols, 1)
        self.left_w, self.right_w = lw, rw

        # ===== spodní lišta: kredit + režimy + hlasy
        bottom, blay = panel("Kredit OpenAI")
        crow = QHBoxLayout()
        self.credit_big = QLabel("—")
        self.credit_big.setStyleSheet(sc(f"color:#ffcf6a; font-family:{MONO}; font-size:20px; font-weight:400;"))
        self.credit_track = QFrame()
        self.credit_track.setFixedHeight(12)
        self.credit_track.setStyleSheet("background:#0f2a3a; border-radius:2px;")
        self.credit_fill = QFrame(self.credit_track)
        self.credit_fill.setStyleSheet("background:qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #1fbfb0, stop:1 #5fffe0);"
                                       "border-radius:2px;")
        self.credit_frac = 0.0
        self.credit_sub = QLabel("")
        self.credit_sub.setStyleSheet(sc(f"color:#6f9bb3; font-family:{MONO}; font-size:11px;"))
        crow.addWidget(self.credit_big)
        crow.addWidget(self.credit_track, 1)
        crow.addWidget(self.credit_sub)
        blay.addLayout(crow)

        from .brains import profiles
        from .voice import voice_profiles
        self.mode_buttons: dict[str, QPushButton] = {}
        self.voice_buttons: dict[str, QPushButton] = {}
        sw = QHBoxLayout()
        ml = QLabel("REŽIM")
        ml.setObjectName("ptitle")
        sw.addWidget(ml)
        for name, prof in profiles(cfg).items():
            b = QPushButton(prof.get("label", name))
            b.clicked.connect(lambda _=False, n=name: self.set_mode(n))
            sw.addWidget(b)
            self.mode_buttons[name] = b
        sw.addStretch()
        blay.addLayout(sw)
        sw2 = QHBoxLayout()
        hl = QLabel("HLAS")
        hl.setObjectName("ptitle")
        w_lbl = max(ml.sizeHint().width(), hl.sizeHint().width()) + 4
        ml.setMinimumWidth(w_lbl)
        hl.setMinimumWidth(w_lbl)
        sw2.addWidget(hl)
        for name, prof in voice_profiles(cfg).items():          # všechny; viditelné jen hlasy režimu
            b = QPushButton(prof.get("label", name))
            b.clicked.connect(lambda _=False, n=name: self.set_voice(n))
            sw2.addWidget(b)
            self.voice_buttons[name] = b
        self.voice_hint = QLabel("")
        self.voice_hint.setStyleSheet(sc("color:#4f8aa6; font-size:12px; padding-left:8px;"))
        sw2.addWidget(self.voice_hint)
        sw2.addStretch()
        self._show_family("openai")
        blay.addLayout(sw2)
        root.addWidget(bottom)
        self.bottom_w = bottom

        # ===== časovače
        for interval, fn in ((1000, self.update_clock), (2000, self.refresh_vitals),
                             (15000, self.update_reminder), (60000, self.refresh_diag),
                             (10 * 60 * 1000, self.refresh_slow)):
            tm = QTimer(self)
            tm.timeout.connect(fn)
            tm.start(interval)
        self.update_clock()
        QTimer.singleShot(800, self.refresh_vitals)
        QTimer.singleShot(1200, self.refresh_slow)
        QTimer.singleShot(1500, self.refresh_diag)
        self.update_reminder()
        self.tele("SYSTEM", "Jarvis startuje – načítám rozpoznávání řeči a hlas…")

    # ------------------------------------------------------------ události
    def on_event(self, kind: str, d: dict):
        if kind == "mic":
            self.show_mic(d["muted"])
            self.tele("MIKROFON", "vypnut" if d["muted"] else "zapnut")
            return
        if kind == "state" and events.mic_muted.is_set() and d["value"] in ("listening", "idle"):
            self.show_mic(True)                       # ztlumeno: nepřepisovat stav na "poslouchám"
            self.stop_btn.setEnabled(False)
            return
        if kind == "state":
            s = d["value"]
            self.orb.set_state(s)
            self.eq.speaking = s == "speaking"
            self.state_lbl.setText(STATE_TEXT.get(s, s))
            self.chip_state.setText("● " + STATE_TEXT.get(s, s).rstrip("…"))
            self.stop_btn.setEnabled(s in ("speaking", "confirm"))
        elif kind == "level":
            if self.orb.state == "listening":
                self.orb.set_level(d["value"])
                self.eq.set_in(d["value"])
        elif kind == "out_level":
            self.eq.set_out(d["value"])
            if self.orb.state == "speaking":
                self.orb.set_level(0.3 + d["value"])
        elif kind == "user":
            self.add_line("user", d["text"])
            self.tele("VSTUP", d["text"][:70])
        elif kind == "jarvis":
            self.add_line("guard" if d.get("guard") else "jarvis", d["text"])
            if d.get("links"):
                self.add_links(d["links"])
            self.last_lbl.setText(d["text"][:160])
        elif kind == "tool":
            ok = d["status"] in ("done", "⏹", "↩", "—")
            self.tele("NÁSTROJ" if ok else "CHYBA", f"{d['name']} … {d['status']}")
            if d["name"] in ("set_reminder", "cancel_reminder"):
                self.update_reminder()
            if d["name"] == "add_calendar_event":
                threading.Thread(target=self._load_calendar, daemon=True).start()
            if d["name"] in ("check_email", "read_email") and d["status"] == "done":
                self.set_diag("Outlook", "OK")
        elif kind == "timing":
            self.timing_lbl.setText("⏱ " + d["text"])
            # odezva = u hlasových modelů čas do prvního zvuku, jinak čas přemýšlení AI
            m = re.search(r"první zvuk ([\d.]+)s", d["text"]) or re.search(r"AI ([\d.]+)s", d["text"])
            if m:
                self.ai_seconds = float(m.group(1))
                self.bar_ai.set(min(1, self.ai_seconds / 10), f"{self.ai_seconds:.1f} s", warn=self.ai_seconds > 6)
            self.set_diag("AI", "OK")
        elif kind == "reminder":
            self.add_line("reminder", d["text"])
            self.tele("PŘIPOMÍNKA", d["text"][:70])
            self.update_reminder()
        elif kind == "confirm":
            self.confirm_text.setText("⚠  " + d["question"])
            self.confirm.show()
            if self.compact:
                self.toggle_compact()
            self.raise_()
            self.activateWindow()
        elif kind == "confirm_done":
            self.confirm.hide()
            a = d.get("answer")
            self.tele("POTVRZENÍ", "ano" if a else ("ne" if a is False else "nerozuměl – zamítnuto"))
        elif kind == "mode":
            from .brains import profiles
            self.highlight(self.mode_buttons, d["name"])
            self.chip_mode.setText(f"REŽIM: {self._mode_label(d['name'])}")
            self._show_family((profiles(self.cfg).get(d["name"]) or {}).get("family", "openai"), d["name"])
            self.tele("REŽIM", self._mode_label(d["name"]))
        elif kind == "voice":
            from .voice import voice_profiles
            label = (voice_profiles(self.cfg).get(d["name"]) or {}).get("label", d["name"])
            self.highlight(self.voice_buttons, d["name"])
            self.chip_voice.setText(f"HLAS: {label}")
            self.tele("HLAS", label)
        elif kind == "ready":
            from .brains import CURRENT
            from .voice import CURRENT_VOICE
            prof = CURRENT.get("profile")
            self.on_event("mode", {"name": prof})
            if CURRENT_VOICE.get("proxy"):
                self.on_event("voice", {"name": CURRENT_VOICE["proxy"].profile})
            mic = d.get("mic") or ""
            self.chip_mic.setText("MIC: " + ("OK" if mic else "—"))
            self.set_diag("Mikrofon", "OK" if mic else "CHYBA", mic[:22])
            stt = d.get("stt")
            if stt:
                self.set_diag("Whisper", "OK", "GPU" if stt == "cuda" else stt)
            self.tele("SYSTEM", "Jarvis online. Oslov ho „Jarvisi, …“ nebo napiš příkaz.")
            self.add_line("system", "Jarvis online. Oslov ho „Jarvisi, …“ nebo napiš příkaz dole.")
        elif kind == "weather":
            self.v_weather.setText(d["value"])
            self.s_weather.setText(d["sub"])
            for (t, ic, tmp, pr), h in zip(self.hour_cols, d.get("hours") or []):
                t.setText(h["cas"])
                ic.setText(h["ikona"])
                tmp.setText(f"{round(h['teplota']) + 0}°")
                pr.setText(f"💧{h['srazky']}%")
        elif kind == "calendar":
            self.today_events = d.get("events") or []
            self.update_reminder()
        elif kind == "attachments":                  # příkaz odeslán → přílohy předány Jarvisovi
            self.add_files_to_chat(d.get("files") or [])
            self.show_attachments()
        elif kind == "fx":
            self.v_fx.setText(d["value"])
            self.s_fx.setText(d["sub"])
            self.s_fx.setStyleSheet(sc(f"color:{d.get('color', '#6f9bb3')}; font-size:11px;"))
            self.s_fx.setToolTip(d.get("tip", ""))
        elif kind == "credit":
            self.credit_big.setText(d["value"])
            self.credit_sub.setText(d["sub"])
            self.credit_frac = d.get("frac", 0.0)
            self.credit_fill.setGeometry(0, 0, int(self.credit_track.width() * self.credit_frac), 12)
            if d.get("frac") is not None:
                self.bar_credit.set(d["frac"], d["value"], warn=d["frac"] < 0.2)
        elif kind == "vitals":
            self.bar_cpu.set(d["cpu"] / 100, f"{d['cpu']:.0f} %", warn=d["cpu"] > 85)
            self.bar_ram.set(d["ram"] / 100, f"{d['ram']:.0f} %", warn=d["ram"] > 85)
            if d.get("gpu") is not None:
                self.bar_gpu.set(d["gpu"] / 100, f"{d['gpu']:.0f} %")
                self.bar_vram.set(d["vram"] / 100, f"{d['vram_gb']:.1f} GB", warn=d["vram"] > 90)
        elif kind == "diag":
            self.diag.update(d["items"])
            self.render_diag()
        elif kind == "tele":
            self.tele(d["tag"], d["text"])
        elif kind == "error":
            self.orb.set_state("error")
            self.state_lbl.setText("CHYBA")
            self.add_line("error", d["text"])
            self.tele("CHYBA", d["text"][:70])

    # ------------------------------------------------------------ výpisy
    # --- postupné vypisování odpovědí Jarvise s blikajícím kurzorem
    CURSOR_CH = "▌"

    def _type_start(self, text: str):
        self._type_flush()
        self._tw_text, self._tw_pos, self._tw_cursor, self._tw_blinks = text, 0, False, 0
        self._tw_step = max(1, len(text) // 180)          # dlouhé texty píše rychleji (max ~5 s)
        if not hasattr(self, "_tw_timer"):
            self._tw_timer = QTimer(self)
            self._tw_timer.timeout.connect(self._type_tick)
        self._tw_timer.start(28)

    def _tw_fmt(self, color: str) -> QTextCharFormat:
        c = self.log.textCursor()
        c.movePosition(QTextCursor.End)
        f = QTextCharFormat(c.charFormat())
        f.setFontWeight(QFont.Weight.Normal)
        f.setForeground(QColor(color))
        return f

    def _tw_cursor_set(self, on: bool):
        c = self.log.textCursor()
        c.movePosition(QTextCursor.End)
        if self._tw_cursor:                                # smazat starý kurzor
            c.movePosition(QTextCursor.Left, QTextCursor.KeepAnchor, 1)
            c.removeSelectedText()
        if on:
            c.insertText(self.CURSOR_CH, self._tw_fmt("#6ff0ff"))
        self._tw_cursor = on

    def _type_tick(self):
        if self._tw_pos < len(self._tw_text):
            self._tw_cursor_set(False)
            chunk = self._tw_text[self._tw_pos:self._tw_pos + self._tw_step]
            self._tw_pos += len(chunk)
            c = self.log.textCursor()
            c.movePosition(QTextCursor.End)
            c.insertText(chunk, self._tw_fmt("#e6f7ff"))
            self._tw_cursor_set(True)
            self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())
            if self._tw_pos >= len(self._tw_text):
                self._tw_timer.setInterval(450)            # dopsáno → kurzor chvíli bliká
        else:
            self._tw_blinks += 1
            self._tw_cursor_set(not self._tw_cursor and self._tw_blinks < 12)
            if self._tw_blinks >= 12:
                self._type_flush()

    def _type_flush(self):
        """Okamžitě dopíše rozepsaný text (přišel nový řádek) a schová kurzor."""
        if not getattr(self, "_tw_text", None):
            return
        self._tw_timer.stop()
        self._tw_cursor_set(False)
        rest = self._tw_text[self._tw_pos:]
        if rest:
            c = self.log.textCursor()
            c.movePosition(QTextCursor.End)
            c.insertText(rest, self._tw_fmt("#e6f7ff"))
        self._tw_text = ""
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def add_line(self, who: str, text: str):
        self._type_flush()
        if who in ("jarvis", "guard") and text.strip():
            now = dt.datetime.now().strftime("%H:%M")
            name, color = {"jarvis": ("JARVIS", "#6ff0ff"), "guard": ("🛡 JARVIS", "#ffd27f")}[who]
            self.log.append(sc(f'<div style="margin:6px 0;"><span style="color:#3f6478; font-size:11px;">'
                               f'{now}</span> <b style="color:{color};">{name}:</b></div>'))
            c = self.log.textCursor()
            c.movePosition(QTextCursor.End)
            c.insertText(" ", self._tw_fmt("#e6f7ff"))
            self._type_start(text.strip())
            return
        t = html.escape(text).replace("\n", "<br>")
        now = dt.datetime.now().strftime("%H:%M")
        styles = {"user": ("TY", "#ffffff"), "jarvis": ("JARVIS", "#6ff0ff"), "guard": ("🛡 JARVIS", "#ffd27f"),
                  "system": ("", "#4f8aa6"), "reminder": ("⏰", "#ffcf6a"), "error": ("CHYBA", "#ff7070")}
        name, color = styles.get(who, ("", "#ccc"))
        if who == "system":
            line = f'<div style="color:{color}; font-size:12px; margin:2px 0;">{now} · {t}</div>'
        else:
            line = (f'<div style="margin:6px 0;"><span style="color:#3f6478; font-size:11px;">{now}</span> '
                    f'<b style="color:{color};">{name}:</b> <span style="color:#e6f7ff;">{t}</span></div>')
        self.log.append(sc(line))
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def add_links(self, links: list[dict]):
        """Karty pod odpovědí: obrázek + klikací název (otevře se v prohlížeči) + cena."""
        from pathlib import Path
        self._type_flush()
        cells = []
        for l in links:
            url = html.escape(l["url"], quote=True)
            name = html.escape(l.get("nazev") or l["url"])
            price = html.escape(l.get("cena") or "")
            img = ""
            if l.get("obrazek_soubor"):
                src = Path(l["obrazek_soubor"]).as_uri()
                img = f'<a href="{url}"><img src="{src}" width="90"></a><br>'
            cells.append(
                f'<td style="padding:6px; vertical-align:top; width:140px;">{img}'
                f'<a href="{url}" style="color:#6ff0ff; text-decoration:none; font-size:12px;">🔗 {name}</a>'
                + (f'<br><span style="color:#ffcf6a; font-size:12px;">{price}</span>' if price else "")
                + "</td>")
        rows = "".join("<tr>" + "".join(cells[i:i + 3]) + "</tr>" for i in range(0, len(cells), 3))
        self.log.append(sc(f'<table style="margin:4px 0 10px 40px;" cellspacing="6">{rows}</table>'))
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def tele(self, tag: str, text: str):
        colors = {"CHYBA": "#ff7070", "NÁSTROJ": "#6ff0c8", "VSTUP": "#ffffff", "SYSTEM": "#4fa8cc",
                  "PŘIPOMÍNKA": "#ffcf6a", "POTVRZENÍ": "#ffb070"}
        now = dt.datetime.now().strftime("%H:%M:%S")
        line = (f'<div style="margin:1px 0; font-size:11px;"><span style="color:#2f5a6e;">[{now}]</span> '
                f'<span style="color:{colors.get(tag, "#7fb8cc")};">{tag}:</span> '
                f'<span style="color:#9cc8d8;">{html.escape(text)}</span></div>')
        self.telemetry.append(sc(line))
        self.telemetry.verticalScrollBar().setValue(self.telemetry.verticalScrollBar().maximum())

    def set_diag(self, name: str, status: str, note: str = ""):
        self.diag[name] = (status, note)
        self.render_diag()

    def render_diag(self):
        colors = {"OK": "#6ff0c8", "IDLE": "#ffcf6a", "—": "#4f7a8c", "CHYBA": "#ff7070"}
        rows = []
        for name, (st, note) in self.diag.items():
            dots = "." * max(2, 14 - len(name))
            n = f' <span style="color:#3f6a7c;">{html.escape(note)}</span>' if note else ""
            rows.append(f'<span style="color:#8fc0d0;">{html.escape(name.upper())}</span>'
                        f'<span style="color:#2f5060;"> {dots} </span>'
                        f'<b style="color:{colors.get(st, "#ccc")};">{st}</b>{n}')
        self.diag_lbl.setText(sc('<div style="font-size:11px; line-height:150%;">' + "<br>".join(rows) + "</div>"))

    # ------------------------------------------------------------ akce
    def send_typed(self):
        from . import attachments
        text = self.input.text().strip()
        if not text and attachments.PENDING:          # jen příloha bez textu
            text = "Podívej se na přiložený soubor a stručně řekni, co v něm je."
        if text:
            events.typed.put(text)
            self.input.clear()

    # ---------- přílohy
    def add_attachments(self, paths):
        from . import attachments
        for p in paths:
            try:
                attachments.add(p)
            except Exception as e:  # noqa: BLE001
                self.tele("CHYBA", f"příloha: {str(e)[:60]}")
        self.show_attachments()

    @staticmethod
    def _thumb_html(path, max_w: int, max_h: int) -> str:
        """Náhled obrázku pro rich text (velikost spočítaná, ať zachová poměr stran)."""
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QImageReader
        size = QImageReader(str(path)).size()
        w, h = size.width(), size.height()
        if w <= 0 or h <= 0:
            return ""
        k = min(max_w / w, max_h / h, 1.0)
        return (f'<img src="{QUrl.fromLocalFile(str(path)).toString()}" '
                f'width="{int(w * k)}" height="{int(h * k)}">')

    def show_attachments(self):
        from . import attachments
        files = list(attachments.PENDING)
        parts = []
        for p in files:
            th = self._thumb_html(p, 60, 40) if attachments.kind(p) == "obrázek" else ""
            parts.append(f"{th} {html.escape(p.name)}" if th else f"📄 {html.escape(p.name)}")
        self.att_lbl.setText(sc(" &nbsp; ".join(parts)))
        self.att_row_w.setVisible(bool(files))
        if files:
            self.tele("PŘÍLOHA", ", ".join(p.name for p in files))

    def add_files_to_chat(self, paths):
        """Odeslané přílohy ukáže v chatu pod tvou zprávou (obrázek jako náhled)."""
        from . import attachments
        self._type_flush()
        for s in paths:
            p = Path(s)
            th = self._thumb_html(p, 260, 180) if attachments.kind(p) == "obrázek" else ""
            body = th if th else f'<span style="color:#9fdcff;">📄 {html.escape(p.name)}</span>'
            self.log.append(sc(f'<div style="margin:2px 0 6px 40px;">{body}</div>'))

    _PATH_RE = re.compile(r'"?(file:///[^\s"]+|[A-Za-z]:\\[^"\r\n]+?\.[A-Za-z0-9]{2,5})"?(?=\s|$)')

    def _paths_to_attachments(self, text: str):
        """Vložená cesta k existujícímu souboru (file:///… nebo C:\\…) se změní na přílohu."""
        from urllib.parse import unquote
        found, rest = [], text
        for m in self._PATH_RE.finditer(text):
            raw = m.group(1)
            p = Path(unquote(raw[8:]) if raw.startswith("file:///") else raw)
            if p.is_file():
                found.append(p)
                rest = rest.replace(m.group(0), "")
        if found:
            self.add_attachments(found)
            self.input.setText(re.sub(r"\s{2,}", " ", rest).strip())

    def _input_menu(self, pos):
        """Menu pravého tlačítka v políčku: „Vložit“ umí i obrázek a soubory ze schránky."""
        menu = self.input.createStandardContextMenu()
        for act in menu.actions():
            if act.text().replace("&", "").lower().startswith(("vložit", "paste")):
                act.triggered.disconnect()
                act.triggered.connect(lambda: self.paste_clipboard() or self.input.paste())
                md = QApplication.clipboard().mimeData()
                act.setEnabled(md.hasText() or md.hasImage() or md.hasUrls())
                break
        menu.exec(self.input.mapToGlobal(pos))

    def paste_clipboard(self):
        md = QApplication.clipboard().mimeData()
        files = [u.toLocalFile() for u in md.urls() if u.isLocalFile()] if md.hasUrls() else []
        if files:
            self.add_attachments(files)
        elif md.hasImage():
            from . import attachments
            attachments.save_clipboard_image(QApplication.clipboard().image())
            self.show_attachments()
        else:
            return False
        self.input.setFocus()
        return True

    def pick_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Přiložit soubor nebo fotku", str(Path.home() / "Desktop"),
            "Podporované (*.png *.jpg *.jpeg *.webp *.gif *.bmp *.pdf *.docx *.txt *.md *.csv);;Všechny soubory (*)")
        if paths:
            self.add_attachments(paths)
            self.input.setFocus()

    def clear_attachments(self):
        from . import attachments
        attachments.clear_pending()
        self.show_attachments()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() or e.mimeData().hasImage():
            e.acceptProposedAction()

    def dropEvent(self, e):
        from . import attachments
        md = e.mimeData()
        paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
        if paths:
            self.add_attachments(paths)
        elif md.hasImage():
            attachments.save_clipboard_image(md.imageData())
            self.show_attachments()
        e.acceptProposedAction()

    def eventFilter(self, obj, ev):
        # Ctrl+V v políčku příkazu: obrázek nebo zkopírované soubory = příloha
        from PySide6.QtCore import QEvent
        if obj is self.input and ev.type() == QEvent.KeyPress and ev.matches(QKeySequence.Paste):
            if self.paste_clipboard():        # obrázek/soubor → příloha; jinak běžné vložení textu
                return True
        return super().eventFilter(obj, ev)

    def stop_speaking(self):
        events.stop_speaking.set()

    def toggle_mic(self):
        events.set_mic(not events.mic_muted.is_set())

    def show_mic(self, muted: bool):
        self.mic_btn.setText("○  MIKROFON VYP" if muted else "●  MIKROFON ZAP")
        self.mic_btn.setProperty("active", "false" if muted else "true")
        self.mic_btn.setStyleSheet("background:#4a1a1a; color:#ffb0b0; border-color:#ff6060;" if muted else "")
        self.mic_btn.style().unpolish(self.mic_btn)
        self.mic_btn.style().polish(self.mic_btn)
        self.chip_mic.setText("MIC: VYP" if muted else "MIC: OK")
        self.chip_mic.setStyleSheet("color:#ff9090; border-color:#7a2a2a; background:rgba(90,20,20,120);"
                                    if muted else "")
        if muted:
            self.orb.set_state("muted")
            self.state_lbl.setText("MIKROFON VYPNUTÝ")
        else:
            self.orb.set_state("listening")
            self.state_lbl.setText(STATE_TEXT["listening"])

    def answer(self, value: bool):
        events.confirm_answer.put(value)
        self.confirm.hide()

    def set_mode(self, name: str):
        from .brains import CURRENT, apply_profile
        if CURRENT.get("brain") is None:
            return
        try:
            apply_profile(CURRENT["brain"], CURRENT["cfg"], name)
        except Exception as e:  # noqa: BLE001
            self.tele("CHYBA", str(e)[:70])

    def set_voice(self, name: str):
        from .voice import CURRENT_VOICE
        proxy = CURRENT_VOICE.get("proxy")
        if proxy is None:
            self.tele("SYSTEM", "Hlas půjde přepnout, až Jarvis naběhne.")
            return
        def do_switch():
            try:
                proxy.switch(name)
            except Exception as e:  # noqa: BLE001
                self.bridge.event.emit("tele", {"tag": "CHYBA", "text": f"hlas {name}: {str(e)[:60]}"})

        from .voice import voice_profiles
        if (voice_profiles(self.cfg).get(name) or {}).get("provider") == "xtts":
            self.tele("SYSTEM", "Načítám místní hlas XTTS (asi 30 s)…")
            threading.Thread(target=do_switch, daemon=True).start()   # ať okno nezamrzne
        else:
            do_switch()

    MODE_INFO = {
        "gpt": "obyčejný mozek OpenAI",
        "gpt-live": "GPT Realtime, rychlý a dražší",
        "gpt-live-plus": "plný GPT Realtime – nejlidštější hlas, nejdražší",
        "gemini": "obyčejný mozek Google, zdarma s limity",
        "gemini-live": "rychlý, zdarma s limity",
    }

    def _show_family(self, family: str, mode: str | None = None):
        """Řádek HLAS ukáže jen hlasy, které aktuální režim umí (GPT → OpenAI, Gemini → Gemini)."""
        from .voice import voice_profiles
        from .brains import profiles
        fam = voice_profiles(self.cfg, family)
        live = bool((profiles(self.cfg).get(mode or "") or {}).get("engine"))
        for n, b in self.voice_buttons.items():
            local = fam.get(n, {}).get("family") == "all"     # místní hlas jen v obyčejných režimech
            b.setVisible(n in fam and not (live and local))
        info = self.MODE_INFO.get(mode or "")
        self.voice_hint.setText(f"{self._mode_label(mode)} – {info}" if info else "")

    def _mode_label(self, name: str | None) -> str:
        from .brains import profiles
        return (profiles(self.cfg).get(name or "") or {}).get("label", name or "")

    @staticmethod
    def highlight(buttons: dict, name: str | None):
        for n, b in buttons.items():
            b.setProperty("active", "true" if n == name else "false")
            b.style().unpolish(b)
            b.style().polish(b)

    def open_settings(self, first_run: bool = False) -> bool:
        """Okno Nastavení; True = uloženo (Jarvis se restartuje)."""
        from .settings_dialog import SettingsDialog
        return SettingsDialog(self, first_run).exec() == SettingsDialog.Accepted

    def toggle_compact(self):
        self.compact = not self.compact
        hide = [self.top_w, self.left_w, self.right_w, self.bottom_w, self.log, self.input,
                self.send_btn, self.brief_btn, self.timing_lbl, self.settings_btn]
        if self.compact:
            self._normal_geom = self.geometry()
            for w in hide:
                w.hide()
            self.last_lbl.show()
            self.compact_btn.setText("⤢  ZVĚTŠIT")
            self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint | Qt.Tool)
            self.show()
            scr = self.screen().availableGeometry()
            self.setGeometry(scr.right() - 320, scr.bottom() - 420, 300, 400)
        else:
            for w in hide:
                w.show()
            self.last_lbl.hide()
            self.compact_btn.setText("⤡  DO ROHU")
            self.setWindowFlags(self.windowFlags() & ~Qt.WindowStaysOnTopHint & ~Qt.Tool)
            self.show()
            if hasattr(self, "_normal_geom"):
                self.setGeometry(self._normal_geom)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.credit_fill.setGeometry(0, 0, int(self.credit_track.width() * self.credit_frac), 12)

    # ------------------------------------------------------------ widgety
    def update_clock(self):
        days = ["PONDĚLÍ", "ÚTERÝ", "STŘEDA", "ČTVRTEK", "PÁTEK", "SOBOTA", "NEDĚLE"]
        now = dt.datetime.now()
        self.clock.setText(now.strftime("%H:%M"))
        self.date.setText(f"{days[now.weekday()]} {now:%d.%m.%Y}")

    def update_reminder(self):
        from .scheduler import STORE
        lines = []
        items = STORE.today()                   # DNES = jen dnešní, ne připomínka za měsíc
        if items:
            i = items[0]
            when = dt.datetime.fromisoformat(i["when"])
            day = "" if when.date() == dt.date.today() else when.strftime("%d.%m. ")
            self.v_rem.setText(f"⏰ {day}{when:%H:%M}")
            lines.append(i["text"][:50] + (f"  (+{len(items) - 1})" if len(items) > 1 else ""))
        for ev in self.today_events[:3]:
            icon = "🎂" if "narozen" in (ev["kalendar"] + ev["nazev"]).lower() else "📅"
            lines.append(f"{icon} {ev['nazev'][:40]}" + ("" if ev.get("celodenni") else f" {ev['kdy'][-5:]}"))
        if not items:
            self.v_rem.setText(lines[0] if lines else "…")
            lines = lines[1:]
        self.s_rem.setText("\n".join(lines))

    def refresh_vitals(self):
        threading.Thread(target=self._load_vitals, daemon=True).start()

    def _load_vitals(self):
        import psutil
        d = {"cpu": psutil.cpu_percent(interval=0.3), "ram": psutil.virtual_memory().percent, "gpu": None}
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total",
                                  "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=3,
                                 creationflags=0x08000000).stdout.strip().splitlines()[0]
            g, used, total = (float(x) for x in out.split(","))
            d.update(gpu=g, vram=used / total * 100, vram_gb=used / 1024)
        except Exception:  # noqa: BLE001
            pass
        self.bridge.event.emit("vitals", d)

    def refresh_diag(self):
        threading.Thread(target=self._load_diag, daemon=True).start()

    def _load_diag(self):
        import psutil
        items = {}
        try:
            socket.create_connection(("api.openai.com", 443), timeout=3).close()
            items["Internet"] = ("OK", "")
        except OSError:
            items["Internet"] = ("CHYBA", "offline")
        items["OpenAI"] = ("OK", "") if os.getenv("OPENAI_API_KEY") else ("—", "bez klíče")
        items["Gemini"] = ("OK", "") if os.getenv("GEMINI_API_KEY") else ("—", "bez klíče")
        running = {p.info["name"].lower() for p in psutil.process_iter(["name"]) if p.info["name"]}
        items["Outlook"] = ("OK", "") if "outlook.exe" in running else ("IDLE", "spustí se sám")
        self.bridge.event.emit("diag", {"items": items})

    def refresh_slow(self):
        for fn in (self._load_weather, self._load_credit, self._load_calendar, self._load_fx):
            threading.Thread(target=fn, daemon=True).start()

    def _load_fx(self):
        try:
            from .currency import eur_czk
            fx = eur_czk()
            z = fx["zmena"]
            arrow, color = ("▲", "#ff9a7a") if z > 0.0005 else (("▼", "#6ff0c8") if z < -0.0005 else ("•", "#6f9bb3"))
            num = lambda x: f"{x:.3f}".replace(".", ",")  # noqa: E731
            self.bridge.event.emit("fx", {
                "value": f"{num(fx['kurz'])} Kč",
                "sub": f"{arrow} {'+' if z > 0 else ''}{num(z)}",
                "tip": f"Kurz ČNB z {fx['datum']:%d.%m.%Y}, změna proti předchozímu dni",
                "color": color})
        except Exception as e:  # noqa: BLE001
            self.bridge.event.emit("fx", {"value": "—", "sub": f"nedostupné ({type(e).__name__})"})

    def _load_calendar(self):
        try:
            from .tools.calendar_outlook import get_calendar
            evs = get_calendar(days=1)["udalosti"]
        except Exception:  # noqa: BLE001
            evs = []
        self.bridge.event.emit("calendar", {"events": evs})

    def _load_weather(self):
        try:
            from .tools.weather import get_weather, hourly
            w = get_weather()
            now = w["ted"]
            try:
                hours = hourly(5)
            except Exception:  # noqa: BLE001
                hours = []

            def deg(x: float) -> str:
                return f"{round(x) + 0:d}"

            self.bridge.event.emit("weather", {
                "hours": hours,
                "value": f"{deg(now['teplota'])} °C  {now['stav']}",
                "sub": f"{w['misto']} · pocitově {deg(now['pocitove'])} °C"})
        except Exception as e:  # noqa: BLE001
            self.bridge.event.emit("weather", {"value": "—", "sub": f"nedostupné ({type(e).__name__})"})

    def _load_credit(self):
        try:
            from . import billing
            s = billing.summary(self.cfg)
            left = s.get("zbyva_odhad_usd")
            total = s.get("zustatek_zadany_usd") or 0
            frac = (left / total) if (left is not None and total) else None
            value = f"{left:.2f} $" if left is not None else f"utraceno {s['utraceno_usd']:.2f} $"
            self.bridge.event.emit("credit", {"value": value, "frac": frac,
                                              "sub": f"dnes {s['dnes_usd']:.2f} $ · z {total:.2f} $"})
        except Exception as e:  # noqa: BLE001
            msg = "chybí Admin klíč v .env" if "Admin" in str(e) else f"nedostupné ({type(e).__name__})"
            self.bridge.event.emit("credit", {"value": "—", "sub": msg})


def run_hud(cfg: dict, voice_loop) -> None:
    """Spustí okno a hlasovou smyčku ve vlákně na pozadí. Zavření okna ukončí Jarvise."""
    # Vlastní identita pro Windows → v hlavním panelu ikona Jarvise, ne Pythonu
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Jarvis.HUD")
    except Exception:  # noqa: BLE001
        pass
    app = QApplication.instance() or QApplication([])
    app.setFont(QFont("Segoe UI", 10))
    icon = ROOT / "jarvis.ico"
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    win = HUD(cfg)
    win.show()
    if (cfg.get("hud") or {}).get("compact_on_start"):
        win.toggle_compact()

    def worker():
        try:
            voice_loop()
        except BaseException as e:  # noqa: BLE001  – i SystemExit (chybí klíč), ať to není tiché zaseknutí
            import traceback
            traceback.print_exc()
            events.emit("error", text=f"{type(e).__name__}: {e}")

    from . import settings_store
    if settings_store.needs_setup():          # první spuštění bez klíčů → nejdřív Nastavení
        QTimer.singleShot(300, lambda: win.open_settings(first_run=True)
                          or threading.Thread(target=worker, daemon=True).start())
    else:
        threading.Thread(target=worker, daemon=True).start()
    app.exec()
    os._exit(0)
