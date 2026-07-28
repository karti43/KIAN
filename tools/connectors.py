from __future__ import annotations

"""App connectors — the RELIABLE way KIAN talks to apps: free API tokens, not
browser automation, not paid APIs.

Credentials live in data/connections.json (local only, gitignored). The user
enters them once in the dashboard Connections tab. First connector: Gmail via
SMTP + a free 16-char App Password (myaccount.google.com → Security → App
passwords). This actually SENDS mail — no Chrome, no Cloudflare.
"""

import json
import logging
import smtplib
import ssl
import urllib.parse
import urllib.request
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email import encoders
from pathlib import Path
from typing import Optional

log = logging.getLogger("kian.connectors")

FILE = Path(__file__).resolve().parent.parent / "data" / "connections.json"


def load() -> dict:
    if FILE.exists():
        try:
            return json.loads(FILE.read_text())
        except Exception:
            pass
    return {}


def save(name: str, cfg: dict) -> None:
    data = load()
    data[name] = cfg
    FILE.write_text(json.dumps(data, indent=2))
    try:
        FILE.chmod(0o600)  # keep credentials owner-only
    except Exception:
        pass


def status() -> dict:
    """Which connectors are configured (never returns the secrets)."""
    data = load()
    g = data.get("gmail", {})
    t = data.get("telegram", {})
    return {
        "gmail": {
            "configured": bool(g.get("address") and g.get("app_password")),
            "address": g.get("address", ""),
        },
        "telegram": {
            "configured": bool(t.get("token") and t.get("chat_id")),
            "bot": t.get("bot", ""),
        },
    }


def _tg_get(token: str, method: str) -> dict:
    with urllib.request.urlopen(
            f"https://api.telegram.org/bot{token}/{method}", timeout=15) as r:
        return json.loads(r.read().decode())


def telegram_connect(token: str, chat_id: str = "") -> dict:
    """Verify the bot token; auto-detect chat_id from a message you sent the bot."""
    token = (token or "").strip()
    try:
        me = _tg_get(token, "getMe")
        if not me.get("ok"):
            return {"ok": False, "error": "Invalid bot token (BotFather gives it to you)."}
    except Exception as e:
        return {"ok": False, "error": f"Can't reach Telegram: {e}"}
    bot = me["result"].get("username", "")
    if not chat_id:
        try:
            for u in reversed(_tg_get(token, "getUpdates").get("result", [])):
                m = u.get("message") or u.get("edited_message")
                if m and m.get("chat", {}).get("id"):
                    chat_id = str(m["chat"]["id"]); break
        except Exception:
            pass
    if not chat_id:
        return {"ok": False, "bot": bot,
                "error": f"Bot @{bot} is valid — now open Telegram, send @{bot} any "
                         f"message, then click Connect again so I can find your chat."}
    save("telegram", {"token": token, "chat_id": chat_id, "bot": bot})
    return {"ok": True, "bot": bot, "chat_id": chat_id}


def telegram_send(text: str) -> dict:
    t = load().get("telegram", {})
    token, chat_id = t.get("token"), t.get("chat_id")
    if not token or not chat_id:
        return {"ok": False, "error": "Telegram not connected."}
    try:
        data = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode()
        with urllib.request.urlopen(
                f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=15) as r:
            j = json.loads(r.read().decode())
        return {"ok": bool(j.get("ok")), "error": None if j.get("ok") else j.get("description")}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def gmail_valid_app_password(pw: str) -> bool:
    return len((pw or "").replace(" ", "")) == 16


def gmail_login_check() -> dict:
    """Try an SMTP login (no email sent) and report exactly what Gmail says."""
    g = load().get("gmail", {})
    addr, pw = g.get("address"), (g.get("app_password") or "").replace(" ", "")
    if not addr or not pw:
        return {"ok": False, "error": "Add your Gmail address and password first."}
    try:
        ctx = ssl.create_default_context()
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ctx, timeout=20) as s:
            s.login(addr, pw)
        return {"ok": True}
    except smtplib.SMTPAuthenticationError:
        return {"ok": False, "error": (
            "Gmail rejected this login. Gmail's SMTP does NOT accept your normal "
            "account password — it requires a 16-char App Password, which only "
            "exists once 2-Step Verification is ON. (Your saved passwords are 12 & "
            "18 chars — neither is an App Password.) Turn on 2-Step Verification, "
            "then create an App Password and paste that.")}
    except Exception as e:
        return {"ok": False, "error": f"Couldn't reach Gmail SMTP: {e}"}


def _gmail_creds():
    g = load().get("gmail", {})
    return g.get("address"), (g.get("app_password") or "").replace(" ", "")


def _gmail_build(addr: str, to: str, subject: str, body: str,
                 attachment_path: Optional[str]) -> MIMEMultipart:
    msg = MIMEMultipart()
    msg["From"] = addr
    msg["To"] = to
    msg["Subject"] = subject
    msg.attach(MIMEText(body, "plain"))
    if attachment_path and Path(attachment_path).exists():
        try:
            p = Path(attachment_path)
            part = MIMEBase("application", "octet-stream")
            part.set_payload(p.read_bytes())
            encoders.encode_base64(part)
            part.add_header("Content-Disposition", f'attachment; filename="{p.name}"')
            msg.attach(part)
        except Exception as e:
            log.warning("attach failed: %s", e)
    return msg


def gmail_save_draft(to: str, subject: str, body: str,
                     attachment_path: Optional[str] = None) -> dict:
    """Save to your Gmail DRAFTS (IMAP APPEND) — does NOT send. Review + send
    from Gmail yourself. Uses the same App Password."""
    import imaplib
    import time as _time
    addr, pw = _gmail_creds()
    if not addr or not pw:
        return {"ok": False, "error": "Gmail not connected — add it in the Connections tab."}
    msg = _gmail_build(addr, to, subject, body, attachment_path)
    try:
        imap = imaplib.IMAP4_SSL("imap.gmail.com")
        imap.login(addr, pw)
        imap.append('"[Gmail]/Drafts"', "\\Draft",
                    imaplib.Time2Internaldate(_time.time()), msg.as_bytes())
        imap.logout()
        return {"ok": True}
    except imaplib.IMAP4.error:
        return {"ok": False, "error": (
            "Gmail rejected the login (IMAP). Needs a 16-char App Password with "
            "2-Step Verification on. Also enable IMAP in Gmail → Settings → "
            "Forwarding and POP/IMAP.")}
    except Exception as e:
        log.warning("gmail draft save failed: %s", e)
        return {"ok": False, "error": str(e)}


def gmail_send(to: str, subject: str, body: str,
               attachment_path: Optional[str] = None) -> dict:
    """Send email via Gmail SMTP. This actually sends — needs explicit approval."""
    addr, pw = _gmail_creds()
    if not addr or not pw:
        return {"ok": False, "error": "Gmail not connected — add it in the Connections tab."}
    msg = _gmail_build(addr, to, subject, body, attachment_path)
    try:
        ctx = ssl.create_default_context()
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ctx, timeout=20) as s:
            s.login(addr, pw)
            s.sendmail(addr, [to], msg.as_string())
        return {"ok": True}
    except smtplib.SMTPAuthenticationError:
        return {"ok": False, "error": "Gmail rejected the login — the App Password is wrong or "
                                      "2-Step Verification isn't on. Regenerate it and retry."}
    except Exception as e:
        log.exception("gmail send failed")
        return {"ok": False, "error": str(e)}
