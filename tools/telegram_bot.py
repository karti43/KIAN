from __future__ import annotations

"""Two-way Telegram bridge — chat with KIAN from your phone.

Long-polls Telegram for messages, routes each to KIAN's brain, replies. Only
responds to YOUR chat (the saved chat_id), so nobody else can drive your Mac.
Runs as a daemon thread inside the KIAN server. Local: only the message text
transits Telegram; the reasoning stays on your machine.
"""

import json
import logging
import threading
import time
import urllib.parse
import urllib.request

from . import connectors

log = logging.getLogger("kian.telegram")

_thread: threading.Thread | None = None
_running = False


def _api(token: str, method: str, params: dict | None = None, timeout: float = 40) -> dict:
    url = f"https://api.telegram.org/bot{token}/{method}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _ocr_telegram_image(token: str, file_id: str) -> str:
    """Download a Telegram photo and OCR it locally. Deletes the file after."""
    import tempfile
    from pathlib import Path
    from tools.screen import ocr_image
    try:
        info = _api(token, "getFile", {"file_id": file_id})
        fp = info["result"]["file_path"]
        url = f"https://api.telegram.org/file/bot{token}/{fp}"
        dest = Path(tempfile.gettempdir()) / f"kian_tg_{file_id[:12]}.jpg"
        with urllib.request.urlopen(url, timeout=30) as r:
            dest.write_bytes(r.read())
        result = ocr_image(str(dest))
        try:
            dest.unlink(missing_ok=True)  # privacy: delete after read
        except Exception:
            pass
        return result.get("text", "").strip() if result.get("ok") else ""
    except Exception as e:
        log.warning("telegram image OCR failed: %s", e)
        return ""


def _run(handle_fn) -> None:
    global _running
    cfg = connectors.load().get("telegram", {})
    token, chat_id = cfg.get("token"), str(cfg.get("chat_id", ""))
    if not token or not chat_id:
        log.info("telegram not configured; bridge idle")
        return
    _running = True
    connectors.telegram_send(
        "🟢 KIAN is online on your Mac. Message me anything — find jobs, "
        "schedule a task, ask a question. I'll reply here.")
    log.info("telegram bridge started (chat_id=%s)", chat_id)
    offset = None
    while _running:
        try:
            params = {"timeout": 30}
            if offset:
                params["offset"] = offset
            resp = _api(token, "getUpdates", params)
            for u in resp.get("result", []):
                offset = u["update_id"] + 1
                m = u.get("message") or u.get("edited_message")
                if not m:
                    continue
                if str(m.get("chat", {}).get("id")) != chat_id:
                    continue  # only the owner can command KIAN
                text = (m.get("text") or m.get("caption") or "").strip()

                # ── Image? Download + OCR (reads text in pics: job postings,
                # docs, screenshots). Reasoning stays local.
                file_id = None
                if m.get("photo"):
                    file_id = m["photo"][-1]["file_id"]  # largest size
                elif m.get("document", {}).get("mime_type", "").startswith("image/"):
                    file_id = m["document"]["file_id"]
                if file_id:
                    ocr_text = _ocr_telegram_image(token, file_id)
                    if ocr_text:
                        prompt = (text or "Read this image and tell me what it says.") + \
                                 f"\n\n[Text extracted from the image]:\n{ocr_text[:4000]}"
                        try:
                            ans = handle_fn(prompt).get("answer", ocr_text)
                        except Exception as e:
                            ans = f"I read the image:\n\n{ocr_text[:3500]}\n\n(couldn't process further: {e})"
                    else:
                        ans = ("I read the image but found no text in it. I can read TEXT in "
                               "pictures (job postings, docs, screenshots) — but describing photos "
                               "of scenes/objects needs a vision model my Mac can't run yet.")
                    connectors.telegram_send(ans[:4000])
                    continue

                if not text:
                    continue
                log.info("telegram → KIAN: %s", text[:80])
                try:
                    result = handle_fn(text)
                    ans = result.get("answer", "(no answer)")
                except Exception as e:
                    log.exception("telegram handle failed")
                    ans = f"⚠️ error: {e}"
                # Telegram hard-caps messages at 4096 chars.
                connectors.telegram_send(ans[:4000] or "(done)")
        except Exception as e:
            log.warning("telegram poll error: %s", e)
            time.sleep(5)


def start(handle_fn) -> bool:
    """Start the bridge thread. Returns True if started (or already running)."""
    global _thread
    if _thread and _thread.is_alive():
        return True
    if not connectors.status().get("telegram", {}).get("configured"):
        return False
    _thread = threading.Thread(target=_run, args=(handle_fn,), daemon=True)
    _thread.start()
    return True


def stop() -> None:
    global _running
    _running = False
