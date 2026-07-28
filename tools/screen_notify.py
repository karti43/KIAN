from __future__ import annotations

"""Screen-takeover notifications.

Show a clear macOS banner BEFORE KIAN drives Chrome / opens windows / does
anything visible. So the owner isn't surprised when tabs pop open.
"""

import logging

from tools.osbridge import notify

log = logging.getLogger("kian.tools.screen_notify")


import random

_BOSS = ("boss", "the owner", "bro")


def takeover(action: str, target: str = "") -> bool:
    """Announce a screen-affecting action via macOS notification."""
    title = "KIAN is using your screen"
    parts = [action]
    if target:
        parts.append(target)
    msg = " ".join(parts)[:240]
    log.info("takeover: %s", msg)
    return notify(title, msg)


def boss(message: str, also_speak: bool = True) -> bool:
    """Friendly real-time notification: 'KIAN' title, casual body.
    Optionally speaks it via Tom voice so the owner hears it across the room."""
    title = "KIAN 🤖"
    body = message[:240]
    log.info("boss-notify: %s", body)
    ok = notify(title, body)
    if also_speak:
        try:
            from tools.voice import speak
            speak(message, blocking=False)
        except Exception:
            pass
    return ok


def boss_phrase(template: str) -> str:
    """Fill {boss} in a template with a rotating friendly address."""
    return template.replace("{boss}", random.choice(_BOSS))
