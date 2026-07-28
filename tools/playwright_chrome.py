from __future__ import annotations

"""Connect to the owner's real running Chrome via the DevTools Protocol.

Why CDP instead of Playwright's bundled Chromium:
  - the owner wants saved LinkedIn/Gmail/etc. logins to work
  - Bundled Chromium has no profile

How it works:
  1. Chrome must be launched with --remote-debugging-port=9222
  2. We connect via http://localhost:9222
  3. We open new tabs in HIS Chrome and drive them like Playwright normally would
  4. File uploads work because Playwright handles <input type=file> properly

Setup helper: scripts/launch_chrome_debug.sh launches Chrome with the flag.
"""

import logging
import os
import shutil
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

log = logging.getLogger("kian.tools.playwright_chrome")

CDP_PORT = int(os.environ.get("KIAN_CDP_PORT", "9222"))
CDP_URL = f"http://localhost:{CDP_PORT}"
ALLOWED_SCHEMES = {"http", "https"}


def cdp_available(port: int = CDP_PORT, timeout: float = 0.5) -> bool:
    """Cheap check — is something listening on the CDP port?"""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def relaunch_chrome_with_debug() -> tuple[bool, str]:
    """Kill any running Chrome and relaunch with --remote-debugging-port.

    DESTRUCTIVE — closes all your tabs. Save first. Returns (ok, message).
    Only call when user explicitly approves.
    """
    # Quit Chrome gracefully via osascript
    subprocess.run(["osascript", "-e", 'tell application "Google Chrome" to quit'],
                    capture_output=True, timeout=5)
    time.sleep(2.0)
    # Force-kill if still alive
    subprocess.run(["pkill", "-x", "Google Chrome"], capture_output=True)
    time.sleep(1.0)
    # Relaunch with the flag
    try:
        subprocess.Popen([
            "open", "-a", "Google Chrome", "--args",
            f"--remote-debugging-port={CDP_PORT}",
        ])
    except Exception as e:
        return False, f"relaunch failed: {e}"
    # Wait for CDP to come up
    for _ in range(20):
        if cdp_available():
            return True, "Chrome relaunched with CDP enabled"
        time.sleep(0.5)
    return False, "Chrome started but CDP port never opened"


def _safe_url(url: str) -> bool:
    try:
        p = urlparse(url)
    except Exception:
        return False
    return p.scheme in ALLOWED_SCHEMES and bool(p.netloc)


@contextmanager
def chrome_session():
    """Context manager — yields a connected Playwright Chrome browser.
    Caller is responsible for opening pages and closing the playwright context."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise RuntimeError(
            "playwright not installed. Run: pip install playwright && playwright install chromium"
        ) from e

    if not cdp_available():
        raise RuntimeError(
            "Chrome isn't running with --remote-debugging-port=9222.\n"
            "Run: bash scripts/launch_chrome_debug.sh"
        )

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(CDP_URL)
        try:
            yield browser
        finally:
            # Don't close the browser — it's the owner's Chrome
            try:
                browser.close()
            except Exception:
                pass


def fill_form_with_upload(
    url: str,
    resume_dict: dict,
    field_patterns: dict,
    resume_file_path: Optional[Path] = None,
    page_wait_ms: int = 4000,
) -> dict:
    """Open `url` in Chrome via CDP, fill fields from resume_dict, optionally
    upload the resume file to any <input type=file> with a resume-ish name.

    Returns:
        {url, filled: [{field, name}], file_uploaded: bool, input_count, error?}

    Does NOT submit. Browser tab stays open for the owner to review + send.
    """
    if not _safe_url(url):
        raise ValueError(f"refusing unsafe URL: {url!r}")

    out = {
        "url": url, "filled": [], "file_uploaded": False,
        "input_count": 0, "error": None,
    }

    try:
        with chrome_session() as browser:
            # Use existing context (the owner's profile) — first available
            contexts = browser.contexts
            if not contexts:
                out["error"] = "no Chrome context available"
                return out
            ctx = contexts[0]
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(page_wait_ms)

            # 1. Fill text/email/tel inputs and textareas
            inputs = page.query_selector_all("input, textarea")
            out["input_count"] = len(inputs)
            available_keys = set(resume_dict.keys())

            for elem in inputs:
                try:
                    if not elem.is_visible() or not elem.is_enabled():
                        continue
                    field_type = (elem.get_attribute("type") or "text").lower()
                    if field_type in ("submit", "button", "hidden", "password",
                                       "file", "checkbox", "radio", "image", "reset"):
                        continue
                    name_attr = (elem.get_attribute("name") or "").lower()
                    id_attr = (elem.get_attribute("id") or "").lower()
                    ph_attr = (elem.get_attribute("placeholder") or "").lower()
                    aria_attr = (elem.get_attribute("aria-label") or "").lower()
                    autocomplete_attr = (elem.get_attribute("autocomplete") or "").lower()
                    hay = " ".join([name_attr, id_attr, ph_attr, aria_attr, autocomplete_attr])

                    matched_key = None
                    for key, patterns in field_patterns.items():
                        if key not in available_keys:
                            continue
                        if any(p in hay for p in patterns):
                            matched_key = key
                            break
                    if matched_key is None:
                        continue
                    value = str(resume_dict[matched_key])
                    elem.fill(value)
                    out["filled"].append({
                        "field": matched_key,
                        "name": name_attr or id_attr or "(unnamed)",
                    })
                except Exception as e:
                    log.debug("input skipped: %s", e)
                    continue

            # 2. Upload resume to first matching file input
            if resume_file_path and Path(resume_file_path).exists():
                file_inputs = page.query_selector_all("input[type='file']")
                for fi in file_inputs:
                    try:
                        # Resume-ish name on the input
                        name_attr = (fi.get_attribute("name") or "").lower()
                        id_attr = (fi.get_attribute("id") or "").lower()
                        accept_attr = (fi.get_attribute("accept") or "").lower()
                        hay = name_attr + " " + id_attr + " " + accept_attr
                        if any(s in hay for s in ("resume", "cv", "curriculum", ".pdf", ".doc")):
                            fi.set_input_files(str(resume_file_path))
                            out["file_uploaded"] = True
                            log.info("uploaded %s to file input %s",
                                     resume_file_path, name_attr or id_attr)
                            break
                    except Exception as e:
                        log.warning("file upload failed: %s", e)
                        continue
                # If no resume-ish file input found, try the first one
                if not out["file_uploaded"] and file_inputs:
                    try:
                        file_inputs[0].set_input_files(str(resume_file_path))
                        out["file_uploaded"] = True
                    except Exception as e:
                        log.warning("first-file-input upload failed: %s", e)

            return out
    except Exception as e:
        out["error"] = str(e)
        return out


def submit_via_cdp() -> dict:
    """Click a submit button on the currently active CDP tab. Returns {ok, strategy, post_url}.
    Caller must get user approval BEFORE calling this."""
    try:
        with chrome_session() as browser:
            contexts = browser.contexts
            if not contexts or not contexts[0].pages:
                return {"ok": False, "strategy": "no active tab", "post_url": None}
            # Take the most-recently-opened page
            page = contexts[0].pages[-1]
            # 1. type=submit button
            btn = page.query_selector("button[type='submit'], input[type='submit']")
            if btn and btn.is_visible() and btn.is_enabled():
                btn.click()
                page.wait_for_timeout(2000)
                return {"ok": True, "strategy": "type=submit", "post_url": page.url}
            # 2. text-matched button
            for sel in ('button:has-text("Submit")', 'button:has-text("Apply")',
                         'button:has-text("Send")', 'button:has-text("Continue")'):
                btn = page.query_selector(sel)
                if btn and btn.is_visible() and btn.is_enabled():
                    btn.click()
                    page.wait_for_timeout(2000)
                    return {"ok": True, "strategy": sel, "post_url": page.url}
            return {"ok": False, "strategy": "no submit element found", "post_url": page.url}
    except Exception as e:
        return {"ok": False, "strategy": f"error: {e}", "post_url": None}
