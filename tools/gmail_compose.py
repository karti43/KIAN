from __future__ import annotations

"""Open a Gmail compose window (in the dedicated KIAN Chrome profile, via CDP)
with To/Subject/Body prefilled AND a local file actually attached.

Never sends — leaves the compose open for the owner to review and hit Send.
This is the only local way to truly attach a file: Chrome 136+ forbids CDP on
the default profile, so automation runs in the KIAN profile where the owner logs
into Gmail once (bash scripts/launch_chrome_debug.sh).
"""

import logging
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from .playwright_chrome import cdp_available, chrome_session

log = logging.getLogger("kian.tools.gmail_compose")

_ATTACH_SELECTORS = (
    'div[command="Files"]',
    'div[role="button"][aria-label*="Attach" i]',
    '[aria-label*="Attach files" i]',
    '[data-tooltip*="Attach files" i]',
    '[aria-label*="Attach" i]',
)


def compose_url(to: str, subject: str = "", body: str = "") -> str:
    url = "https://mail.google.com/mail/u/0/?view=cm&fs=1&tf=cm&to=" + quote(to)
    if subject:
        url += "&su=" + quote(subject)
    if body:
        url += "&body=" + quote(body)
    return url


def open_compose(to: str, subject: str, body: str,
                 attachment_path: Optional[str] = None,
                 wait_ms: int = 4500) -> dict:
    """Returns {ok, attached, needs_setup?, needs_login?, error?, url}."""
    url = compose_url(to, subject, body)
    result = {"ok": False, "attached": False, "url": url}

    if not cdp_available():
        result["needs_setup"] = True
        result["error"] = ("KIAN Chrome (CDP on :9222) isn't running. Launch it once with "
                           "`bash scripts/launch_chrome_debug.sh` and sign into Gmail there.")
        return result

    try:
        with chrome_session() as browser:
            ctx = browser.contexts[0] if browser.contexts else browser.new_context()
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(wait_ms)

            # Not signed into Gmail in the KIAN profile?
            if "accounts.google.com" in page.url or "signin" in page.url.lower():
                result["needs_login"] = True
                result["error"] = ("Not signed into Gmail in the KIAN Chrome profile. "
                                   "Log into mail.google.com in that window, then retry.")
                return result

            if attachment_path and Path(attachment_path).exists():
                result["attached"] = _attach_file(page, attachment_path)

            result["ok"] = True
            return result
    except Exception as e:
        log.warning("compose failed: %s", e)
        result["error"] = str(e)
        return result


def _attach_file(page, attachment_path: str) -> bool:
    """Attach a file to the open compose. Primary path: trigger Gmail's attach
    button and satisfy the file chooser; fallback: set the hidden file input."""
    # Wait for the compose toolbar (attach button) to actually render.
    try:
        page.wait_for_selector('div[command="Files"], [aria-label*="Attach" i]',
                               timeout=8000)
    except Exception:
        pass
    # Primary: file-chooser via the paperclip button.
    for sel in _ATTACH_SELECTORS:
        try:
            btn = page.query_selector(sel)
            if not btn or not btn.is_visible():
                continue
            with page.expect_file_chooser(timeout=8000) as fc_info:
                btn.click()
            fc_info.value.set_files(str(attachment_path))
            page.wait_for_timeout(2500)  # let the upload register
            log.info("attached %s via file chooser", attachment_path)
            return True
        except Exception as e:
            log.debug("attach via %s failed: %s", sel, e)
            continue
    # Fallback: set the hidden <input type=file> directly.
    try:
        fi = page.query_selector("input[type=file]")
        if fi:
            fi.set_input_files(str(attachment_path))
            page.wait_for_timeout(2000)
            log.info("attached %s via hidden input", attachment_path)
            return True
    except Exception as e:
        log.warning("hidden-input attach failed: %s", e)
    return False
