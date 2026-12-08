"""Okno Nastavení: jméno, podpis, město, Outlook, klíče a citlivost mikrofonu – bez ručního editování souborů."""
from __future__ import annotations

import os
import subprocess
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QVBoxLayout)

from . import settings_store
from .config import ROOT

MIC_CHOICES = [("Automaticky (doporučeno)", None), ("Citlivější – když tě neslyší", 0.005),
               ("Velmi citlivý", 0.003), ("Méně citlivý – když chytá okolí", 0.015)]
KEY_INFO = {
    "GEMINI_API_KEY": ("Klíč Google Gemini", "zdarma: aistudio.google.com/apikey"),
    "OPENAI_API_KEY": ("Klíč OpenAI", "placené: platform.openai.com/api-keys"),
}

EXTRA_STYLE = """
QDialog { background: #050a10; }
QComboBox { background: #081622; border: 1px solid #1f5470; border-radius: 4px; color: #e6f7ff; padding: 6px; }
QComboBox QAbstractItemView { background: #081622; color: #e6f7ff; selection-background-color: #0f5a72; }
QLabel#hint { color: #4f8fa8; font-size: 11px; }
QLabel#head { color: #5fe8ff; font-size: 16px; font-weight: 600; }
"""


class SettingsDialog(QDialog):
    def __init__(self, parent=None, first_run: bool = False):
        super().__init__(parent)
        self.setWindowTitle("Jarvis – nastavení")
        self.setStyleSheet((parent.styleSheet() if parent else "") + EXTRA_STYLE)
        self.setMinimumWidth(560)
        cur = settings_store.current()
        lay = QVBoxLayout(self)
        head = QLabel("Vítej! Než začneš, vyplň pár údajů." if first_run else "Nastavení")
        head.setObjectName("head")
        lay.addWidget(head)
        if first_run:
            hint = QLabel("Stačí aspoň jeden klíč – Gemini je zdarma. Všechno jde později změnit tlačítkem ⚙.")
            hint.setObjectName("hint")
            hint.setWordWrap(True)
            lay.addWidget(hint)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.user_name = QLineEdit(cur["user_name"])
        self.user_name.setPlaceholderText("např. Petře, Jano (5. pád)")
        form.addRow("Jak tě má oslovovat:", self.user_name)
        self.signature = QLineEdit(cur["signature"])
        self.signature.setPlaceholderText("např. Petr Novák")
        form.addRow("Podpis pod e-maily:", self.signature)
        self.location = QLineEdit(cur["location"])
        self.location.setPlaceholderText("např. Brno")
        form.addRow("Město pro počasí:", self.location)
        self.provider = QComboBox()
        for text, val in (("Vypnuto – Jarvis na poštu nesahá", "off"), ("Outlook", "outlook"),
                          ("Gmail", "gmail"), ("Outlook + Gmail", "both")):
            self.provider.addItem(text, val)
        self.provider.setCurrentIndex(max(0, self.provider.findData(cur["provider"])))
        form.addRow("Pošta:", self.provider)
        self.client = QComboBox()
        self.client.addItem("Nový Outlook", "new")
        self.client.addItem("Klasický Outlook", "classic")
        self.client.setCurrentIndex(0 if cur["client"] == "new" else 1)
        form.addRow("Outlook:", self.client)
        self.gmail_addr = QLineEdit(cur["gmail_address"])
        self.gmail_addr.setPlaceholderText("např. jan.novak@gmail.com")
        form.addRow("Gmail adresa:", self.gmail_addr)
        self.gmail_pw = QLineEdit()
        self.gmail_pw.setEchoMode(QLineEdit.Password)
        self.gmail_pw.setPlaceholderText("uložené – nech prázdné, ať zůstane" if cur["has_gmail_password"]
                                         else "16 písmen, NE tvoje heslo ke Gmailu")
        pw_box = QVBoxLayout()
        pw_box.setSpacing(2)
        pw_box.addWidget(self.gmail_pw)
        pw_hint = QLabel("vytvoříš na myaccount.google.com/apppasswords (chce zapnuté dvoufázové ověření)")
        pw_hint.setObjectName("hint")
        pw_box.addWidget(pw_hint)
        form.addRow("Heslo aplikace:", pw_box)
        self._form = form

        def update_visibility():
            p = self.provider.currentData()
            for w, show in ((self.client, p in ("outlook", "both")),
                            (self.gmail_addr, p in ("gmail", "both")), (self.gmail_pw, p in ("gmail", "both")),
                            (pw_hint, p in ("gmail", "both"))):
                w.setVisible(show)
                lbl = form.labelForField(w)
                if lbl:
                    lbl.setVisible(show)
            lbl = form.labelForField(pw_box)
            if lbl:
                lbl.setVisible(p in ("gmail", "both"))
            self.adjustSize()
        self.provider.currentIndexChanged.connect(update_visibility)
        self._update_visibility = update_visibility

        self.keys: dict[str, QLineEdit] = {}
        for k, (label, where) in KEY_INFO.items():
            e = QLineEdit()
            e.setEchoMode(QLineEdit.Password)
            e.setPlaceholderText("uložený – nech prázdné, ať zůstane" if cur["has_key"][k] else "vlož klíč")
            self.keys[k] = e
            row = QVBoxLayout()
            row.setSpacing(2)
            row.addWidget(e)
            h = QLabel(where)
            h.setObjectName("hint")
            row.addWidget(h)
            form.addRow(label + ":", row)

        self.ha_url = QLineEdit(cur["ha_url"])
        self.ha_url.setPlaceholderText("nepovinné, např. http://homeassistant.local:8123")
        form.addRow("Home Assistant:", self.ha_url)
        self.ha_token = QLineEdit()
        self.ha_token.setEchoMode(QLineEdit.Password)
        self.ha_token.setPlaceholderText("uložený – nech prázdné, ať zůstane" if cur["has_ha_token"]
                                         else "dlouhodobý přístupový token")
        ha_box = QVBoxLayout()
        ha_box.setSpacing(2)
        ha_box.addWidget(self.ha_token)
        ha_hint = QLabel("v Home Assistantu: Profil → Zabezpečení → Dlouhodobé přístupové tokeny")
        ha_hint.setObjectName("hint")
        ha_box.addWidget(ha_hint)
        form.addRow("Token HA:", ha_box)

        self.mic = QComboBox()
        for text, val in MIC_CHOICES:
            self.mic.addItem(text, val)
        mt = cur["mic_threshold"]
        idx = next((i for i, (_, v) in enumerate(MIC_CHOICES) if v == mt), None)
        if idx is None:
            self.mic.addItem(f"Vlastní ({mt})", mt)
            idx = self.mic.count() - 1
        self.mic.setCurrentIndex(idx)
        form.addRow("Mikrofon:", self.mic)
        lay.addLayout(form)

        note = QLabel("Po uložení se Jarvis sám restartuje (asi 10 s).")
        note.setObjectName("hint")
        lay.addWidget(note)
        btns = QHBoxLayout()
        btns.addStretch()
        cancel = QPushButton("Zrušit")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Uložit a restartovat")
        save.setObjectName("yes")
        save.clicked.connect(self.save)
        btns.addWidget(cancel)
        btns.addWidget(save)
        lay.addLayout(btns)
        self._update_visibility()

    def save(self):
        keys = {k: e.text() for k, e in self.keys.items()}
        cur = settings_store.current()
        if not any(cur["has_key"].values()) and not any(v.strip() for v in keys.values()):
            QMessageBox.warning(self, "Jarvis", "Vlož aspoň jeden klíč (Gemini je zdarma).")
            return
        provider = self.provider.currentData()
        if provider in ("gmail", "both"):
            addr = self.gmail_addr.text().strip()
            pw = self.gmail_pw.text().replace(" ", "").strip()
            if not addr or "@" not in addr:
                QMessageBox.warning(self, "Jarvis", "Vyplň Gmail adresu.")
                return
            if not pw and not cur["has_gmail_password"]:
                QMessageBox.warning(self, "Jarvis", "Vyplň heslo aplikace pro Gmail.")
                return
            if pw or addr.lower() != cur["gmail_address"].lower():      # nové údaje → nejdřív ověřit
                from .tools import _gmail
                QApplication.setOverrideCursor(Qt.WaitCursor)
                try:
                    _gmail.test_login(addr, pw or settings_store.read_env().get("GMAIL_APP_PASSWORD", ""))
                except Exception as e:  # noqa: BLE001
                    QApplication.restoreOverrideCursor()
                    QMessageBox.critical(self, "Jarvis", f"Ke Gmailu se nepodařilo přihlásit:\n{e}")
                    return
                QApplication.restoreOverrideCursor()
            keys["GMAIL_ADDRESS"] = addr
            if pw:
                keys["GMAIL_APP_PASSWORD"] = pw
        ha_url = self.ha_url.text().strip().rstrip("/")
        ha_token = self.ha_token.text().strip()
        if ha_url or ha_token:
            if ha_url and not ha_url.startswith(("http://", "https://")):
                ha_url = "http://" + ha_url
            if not ha_url:
                QMessageBox.warning(self, "Jarvis", "Vyplň adresu Home Assistantu.")
                return
            if not ha_token and not cur["has_ha_token"]:
                QMessageBox.warning(self, "Jarvis", "Vyplň token Home Assistantu.")
                return
            if ha_token or ha_url != cur["ha_url"]:                     # nové údaje → nejdřív ověřit
                from .tools import home_assistant
                QApplication.setOverrideCursor(Qt.WaitCursor)
                try:
                    home_assistant.test_connection(
                        ha_url, ha_token or settings_store.read_env().get("HA_TOKEN", ""))
                except Exception as e:  # noqa: BLE001
                    QApplication.restoreOverrideCursor()
                    QMessageBox.critical(self, "Jarvis", f"K Home Assistantu se nepodařilo připojit:\n{e}")
                    return
                QApplication.restoreOverrideCursor()
            keys["HA_URL"] = ha_url
            if ha_token:
                keys["HA_TOKEN"] = ha_token
        try:
            settings_store.save({"user_name": self.user_name.text(), "signature": self.signature.text(),
                                 "location": self.location.text(), "client": self.client.currentData(),
                                 "provider": provider,
                                 "mic_threshold": self.mic.currentData(), "keys": keys})
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Jarvis", f"Uložení se nepovedlo:\n{e}")
            return
        self.accept()
        restart()


def restart() -> None:
    """Spustí nového Jarvise (počká, až tenhle skončí) a ukončí tenhle."""
    env = dict(os.environ, JARVIS_WAIT_PID=str(os.getpid()))
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([sys.executable, str(ROOT / "main.py"), *sys.argv[1:]], cwd=str(ROOT), env=env,
                     creationflags=flags, close_fds=True)
    QApplication.quit()
