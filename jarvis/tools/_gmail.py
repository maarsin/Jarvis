"""Gmail přes IMAP/SMTP s heslem aplikace (GMAIL_ADDRESS, GMAIL_APP_PASSWORD v .env).

Zprávy se navenek chovají jako položky Outlooku (Subject, Body, ReceivedTime, Delete()…),
takže je stejné nástroje v email_outlook.py umí číst, hledat, mazat i odpovídat na ně."""
from __future__ import annotations

import email
import imaplib
import os
import re
import smtplib
import threading
import time
from datetime import datetime
from email.message import EmailMessage
from email.policy import default as POLICY
from email.utils import formataddr, getaddresses, make_msgid, parseaddr

IMAP_HOST, SMTP_HOST = "imap.gmail.com", "smtp.gmail.com"
STORE_ID = "gmail"
ACCOUNT = "Gmail"
_lock = threading.RLock()
_conn: imaplib.IMAP4_SSL | None = None
_special: dict[str, str] = {}          # \All, \Trash, \Drafts → název složky (podle jazyka účtu)


class GmailNotConfigured(RuntimeError):
    pass


def creds() -> tuple[str, str]:
    addr = (os.getenv("GMAIL_ADDRESS") or "").strip()
    pw = (os.getenv("GMAIL_APP_PASSWORD") or "").replace(" ", "").strip()
    if not addr or not pw:
        raise GmailNotConfigured("Gmail není nastavený – v okně ⚙ Nastavení vyplň adresu a heslo aplikace.")
    return addr, pw


def address() -> str:
    return (os.getenv("GMAIL_ADDRESS") or "").strip().lower()


def test_login(addr: str, password: str) -> None:
    """Ověří přihlášení (pro okno Nastavení). Výjimka = nejde."""
    c = imaplib.IMAP4_SSL(IMAP_HOST, timeout=15)
    try:
        c.login(addr.strip(), password.replace(" ", "").strip())
    except imaplib.IMAP4.error as e:
        raise PermissionError("Gmail přihlášení odmítl – zkontroluj adresu a heslo aplikace "
                              "(16 písmen z myaccount.google.com/apppasswords).") from e
    finally:
        try:
            c.logout()
        except Exception:  # noqa: BLE001
            pass


def _connect() -> imaplib.IMAP4_SSL:
    global _conn
    if _conn is not None:
        try:
            _conn.noop()
            return _conn
        except Exception:  # noqa: BLE001
            _conn = None
    addr, pw = creds()
    c = imaplib.IMAP4_SSL(IMAP_HOST, timeout=20)
    try:
        c.login(addr, pw)
    except imaplib.IMAP4.error as e:
        raise PermissionError("Gmail přihlášení selhalo – zkontroluj heslo aplikace v okně ⚙ Nastavení.") from e
    _conn = c
    if not _special:
        typ, data = c.list()
        for line in data or []:
            s = line.decode("utf-8", "replace")
            mt = re.search(r'\(([^)]*)\)\s+"[^"]*"\s+(.+)$', s)
            if not mt:
                continue
            for flag in ("\\All", "\\Trash", "\\Drafts"):
                if flag in mt.group(1):
                    _special[flag] = mt.group(2).strip()
    return c


def _folder(key: str) -> str:
    return {"INBOX": "INBOX", "ALL": _special.get("\\All", '"[Gmail]/All Mail"')}[key]


def _select(c, key: str, readonly: bool = True) -> None:
    typ, _ = c.select(_folder(key), readonly=readonly)
    if typ != "OK":
        raise RuntimeError(f"Gmail: složku {key} nejde otevřít.")


class _Props:
    def __init__(self, mail: "GmailMail"):
        self.mail = mail

    def GetProperty(self, _name):            # noqa: N802 – jako Outlook (PR_TRANSPORT_MESSAGE_HEADERS)
        return self.mail.raw_headers


class _Recip:
    def __init__(self, name: str, addr: str):
        self.Name, self.Address = name, addr
        self.AddressEntry = type("AE", (), {"Type": "SMTP", "Address": addr})()


class _Parent:
    StoreID = STORE_ID
    Name = "Doručená pošta"


class GmailMail:
    """Jedna zpráva z Gmailu s rozhraním podobným Outlooku."""
    Class = 43
    SenderEmailType = "SMTP"
    Parent = _Parent()

    def __init__(self, key: str, uid: str, header_bytes: bytes, flags: str, internaldate: datetime):
        self.key, self.uid = key, uid
        self.EntryID = f"{key}:{uid}"
        h = email.message_from_bytes(header_bytes, policy=POLICY)
        self.raw_headers = header_bytes.decode("utf-8", "replace")
        self.Subject = str(h.get("Subject") or "")
        name, addr = parseaddr(str(h.get("From") or ""))
        self.SenderName, self.SenderEmailAddress = name or addr, addr
        self.To = str(h.get("To") or "")
        self.CC = str(h.get("Cc") or "")
        self.message_id = str(h.get("Message-ID") or "")
        self.references = str(h.get("References") or "")
        self.UnRead = "\\Seen" not in flags
        self.ReceivedTime = internaldate
        self._body: str | None = None
        self.PropertyAccessor = _Props(self)

    @property
    def Recipients(self):                    # noqa: N802
        return [_Recip(n, a) for n, a in getaddresses([self.To, self.CC]) if a]

    @property
    def Body(self) -> str:                   # noqa: N802
        if self._body is None:
            with _lock:
                c = _connect()
                _select(c, self.key)
                typ, data = c.uid("FETCH", self.uid, "(BODY.PEEK[]<0.200000>)")   # PEEK = neoznačí přečteno
            raw = next((p[1] for p in data or [] if isinstance(p, tuple)), b"")
            self._body = _text(email.message_from_bytes(raw, policy=POLICY))
        return self._body

    def Delete(self) -> None:                # noqa: N802 – do Koše (jde vrátit)
        with _lock:
            c = _connect()
            _select(c, self.key, readonly=False)
            trash = _special.get("\\Trash")
            if not trash:
                raise RuntimeError("Gmail: nenašel jsem Koš.")
            typ, _ = c.uid("MOVE", self.uid, trash)
            if typ != "OK":
                c.uid("COPY", self.uid, trash)
                c.uid("STORE", self.uid, "+FLAGS", "(\\Deleted)")
                c.expunge()


def _text(msg) -> str:
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
        if part is None:
            return ""
        txt = part.get_content()
        if part.get_content_subtype() == "html":
            txt = re.sub(r"(?is)<(script|style).*?</\1>", " ", txt)
            txt = re.sub(r"(?s)<br\s*/?>|</p>", "\n", txt)
            txt = re.sub(r"(?s)<[^>]+>", " ", txt)
            import html
            txt = html.unescape(txt)
        return txt
    except Exception:  # noqa: BLE001 – rozbitá / zkrácená zpráva
        return ""


def _fetch_headers(c, key: str, uids: list[bytes]) -> list[GmailMail]:
    if not uids:
        return []
    typ, data = c.uid("FETCH", b",".join(uids).decode(), "(FLAGS INTERNALDATE BODY.PEEK[HEADER])")
    out = []
    for p in data or []:
        if not isinstance(p, tuple):
            continue
        meta = p[0].decode("utf-8", "replace")
        uid = re.search(r"UID (\d+)", meta)
        if not uid:
            continue
        flags = (re.search(r"FLAGS \(([^)]*)\)", meta) or [None, ""])[1]
        tt = imaplib.Internaldate2tuple(p[0])
        when = datetime.fromtimestamp(time.mktime(tt)) if tt else datetime.now()
        out.append(GmailMail(key, uid.group(1), p[1], flags, when))
    return out


def recent(unread_only: bool = False, limit: int = 30) -> list[GmailMail]:
    with _lock:
        c = _connect()
        _select(c, "INBOX")
        typ, data = c.uid("SEARCH", None, "UNSEEN" if unread_only else "ALL")
        uids = (data[0] or b"").split()[-limit:]
        mails = _fetch_headers(c, "INBOX", uids)
    mails.sort(key=lambda m: m.ReceivedTime, reverse=True)
    return mails


def unread_count() -> int:
    with _lock:
        c = _connect()
        typ, data = c.status("INBOX", "(UNSEEN)")
    mt = re.search(rb"UNSEEN (\d+)", (data or [b""])[0] or b"")
    return int(mt.group(1)) if mt else 0


def search(words: list[str], limit: int = 10) -> list[GmailMail]:
    """Hledání jako v Gmailu (všechna pošta vč. odeslané)."""
    q = " ".join(w for w in words if w.strip())
    with _lock:
        c = _connect()
        _select(c, "ALL")
        c.literal = q.encode("utf-8")
        typ, data = c.uid("SEARCH", "CHARSET", "UTF-8", "X-GM-RAW")
        uids = (data[0] or b"").split()[-limit:]
        mails = _fetch_headers(c, "ALL", uids)
    mails.sort(key=lambda m: m.ReceivedTime, reverse=True)
    return mails


def get(entry_id: str) -> GmailMail:
    key, uid = entry_id.split(":", 1)
    with _lock:
        c = _connect()
        _select(c, key)
        found = _fetch_headers(c, key, [uid.encode()])
    if not found:
        raise LookupError("Ten e-mail v Gmailu už není (možná je smazaný).")
    return found[0]


def _build(to: str, subject: str, body: str, cc: str = "", reply_to: GmailMail | None = None) -> EmailMessage:
    addr, _ = creds()
    msg = EmailMessage()
    msg["From"] = formataddr((os.getenv("JARVIS_SIGNATURE") or "", addr)) if os.getenv("JARVIS_SIGNATURE") else addr
    msg["To"] = to
    if cc:
        msg["Cc"] = cc.replace(";", ",")
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid(domain=addr.split("@")[-1])
    if reply_to is not None and reply_to.message_id:
        msg["In-Reply-To"] = reply_to.message_id
        msg["References"] = (reply_to.references + " " + reply_to.message_id).strip()
    msg.set_content(body)
    return msg


def send(to: str, subject: str, body: str, cc: str = "", reply_to: GmailMail | None = None) -> str:
    addr, pw = creds()
    msg = _build(to, subject, body, cc, reply_to)
    with smtplib.SMTP_SSL(SMTP_HOST, 465, timeout=30) as s:
        s.login(addr, pw)
        s.send_message(msg)                  # Gmail si kopii sám uloží do Odeslané pošty
    return f"Odesláno z Gmailu ({to})."


def save_draft(to: str, subject: str, body: str, cc: str = "", reply_to: GmailMail | None = None) -> str:
    msg = _build(to, subject, body, cc, reply_to)
    with _lock:
        c = _connect()
        drafts = _special.get("\\Drafts")
        if not drafts:
            raise RuntimeError("Gmail: nenašel jsem složku Koncepty.")
        c.append(drafts, "(\\Draft)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
    return "Koncept je uložený v Gmailu ve složce Koncepty – uživatel ho tam zkontroluje a odešle."
