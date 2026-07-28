from __future__ import annotations

"""OS bridge — narrow, audited macOS integration.

Design rules:
1. No `shell=True`. Every subprocess call uses a fixed argv list.
2. URL openers reject any scheme except http/https.
3. No "run arbitrary command" function exists. Period.
4. Each capability is one function. Add new ones explicitly.
"""

import logging
import subprocess
from urllib.parse import urlparse

log = logging.getLogger("kian.tools.osbridge")

ALLOWED_URL_SCHEMES = {"http", "https"}


def _safe_url(url: str) -> bool:
    try:
        p = urlparse(url)
    except Exception:
        return False
    return p.scheme in ALLOWED_URL_SCHEMES and bool(p.netloc)


def open_url(url: str) -> bool:
    """Open URL in the user's default browser via macOS `open`."""
    if not _safe_url(url):
        log.warning("refusing to open unsafe url: %r", url)
        return False
    try:
        subprocess.run(["open", url], check=True, timeout=10)
        return True
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        log.warning("open %s failed: %s", url, e)
        return False


def open_url_in_app(url: str, app: str) -> bool:
    """Open URL specifically in `app` (e.g. 'Google Chrome', 'Safari', 'Firefox').
    Critically: this runs `open -a <app> <url>` — a single call. Do NOT
    combine `open_app(...)` + `open_url(...)` to "send to app", because
    `open_url` uses the default browser and will route the URL there
    regardless of which app you previously focused."""
    if not _safe_url(url):
        log.warning("refusing to open unsafe url: %r", url)
        return False
    try:
        subprocess.run(["open", "-a", app, url], check=True, timeout=10)
        return True
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        log.info("open %s in %s failed (%s); falling back to default browser", url, app, e)
        return open_url(url)


def open_url_in_chrome(url: str) -> bool:
    return open_url_in_app(url, "Google Chrome")


def open_url_in_safari(url: str) -> bool:
    return open_url_in_app(url, "Safari")


def open_app(app_name: str) -> bool:
    """Open a macOS app by display name (e.g. 'Calendar', 'Notes')."""
    # Allow letters, numbers, spaces, hyphens, dots only — keep input shape sane.
    if not app_name or not all(c.isalnum() or c in " -.&" for c in app_name):
        log.warning("refusing weird app name: %r", app_name)
        return False
    try:
        subprocess.run(["open", "-a", app_name], check=True, timeout=10)
        return True
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        log.warning("open app %s failed: %s", app_name, e)
        return False


def notify(title: str, message: str) -> bool:
    """macOS notification banner via osascript."""
    # Escape double quotes so they can't break out of the AppleScript string.
    t = (title or "KIAN").replace("\\", "\\\\").replace('"', '\\"')
    m = (message or "").replace("\\", "\\\\").replace('"', '\\"')
    script = f'display notification "{m}" with title "{t}"'
    try:
        subprocess.run(["osascript", "-e", script], check=True, timeout=5)
        return True
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        log.warning("notify failed: %s", e)
        return False
