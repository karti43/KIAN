"""
kian/tools/selenium_attach.py
------------------------------
Thin shim — all logic now lives in chrome_session.py.
This file is kept so existing imports don't break.
"""
from kian.tools.chrome_session import (   # noqa: F401  re-export
    launch_chrome,
    attach_selenium,
    ChromeSession,
)
