#!/usr/bin/env python3
"""KIAN watchdog — tells you on Telegram when KIAN goes down (and comes back).

KIAN can't message you when it crashes (it's dead), so this runs OUTSIDE the
server on a timer (launchd, every 5 min), pings /health, and alerts you.
Only alerts on STATE CHANGE, so it never spams.

    python3 tools/watchdog.py            # check + alert
    python3 tools/watchdog.py --restart  # also try to bring KIAN back up
"""

import json
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

STATE = ROOT / "data" / "watchdog_state.json"
HEALTH = "http://127.0.0.1:8765/health"


def is_alive() -> bool:
    try:
        with urllib.request.urlopen(HEALTH, timeout=5) as r:
            return bool(json.loads(r.read().decode()).get("ok"))
    except Exception:
        return False


def _was_down() -> bool:
    try:
        return bool(json.loads(STATE.read_text()).get("down"))
    except Exception:
        return False


def _save(down: bool) -> None:
    try:
        STATE.write_text(json.dumps({"down": down}))
    except Exception:
        pass


def _tell(msg: str) -> None:
    try:
        from tools import connectors
        if connectors.status().get("telegram", {}).get("configured"):
            connectors.telegram_send(msg)
    except Exception as e:
        print(f"telegram alert failed: {e}")


def main() -> int:
    up, was_down = is_alive(), _was_down()
    if up:
        if was_down:
            _tell("🟢 KIAN is back ONLINE on your Mac.")
        _save(False)
        print("KIAN: up")
        return 0

    # Down
    if not was_down:
        _tell("🔴 KIAN is OFFLINE on your Mac. I'll tell you when it's back.")
    _save(True)
    print("KIAN: DOWN")

    if "--restart" in sys.argv:
        print("attempting restart via run.sh…")
        try:
            subprocess.Popen(["bash", str(ROOT / "run.sh")],
                             cwd=str(ROOT), stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,
                             env={**__import__("os").environ, "KIAN_NO_OPEN": "1"})
        except Exception as e:
            print(f"restart failed: {e}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
