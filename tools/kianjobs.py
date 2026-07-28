from __future__ import annotations

"""Bridge to the kian-jobs pipeline (the single source of truth for job search).

kian-jobs is a sibling project (~/kian-jobs) with its own Flask dashboard on
port 5001 and a richer deep-dive pipeline (fetch JD → score → tailor → PDF →
apply). KIAN orchestrates and guides it rather than duplicating the scraping.
"""

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional
from urllib import request as _urlrequest

KIANJOBS_DIR = Path(os.environ.get("KIANJOBS_DIR", str(Path.home() / "kian-jobs")))
KIANJOBS_PORT = int(os.environ.get("KIANJOBS_PORT", "5001"))
BASE_URL = f"http://127.0.0.1:{KIANJOBS_PORT}"

_proc: Optional[subprocess.Popen] = None


def installed() -> bool:
    return (KIANJOBS_DIR / "dashboard.py").exists()


def dashboard_up() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", KIANJOBS_PORT)) == 0


def start_dashboard(wait_seconds: float = 4.0, log_path: Optional[Path] = None) -> bool:
    """Launch the kian-jobs Flask dashboard (its own venv). Returns True if it
    is up (already, or bound within wait_seconds)."""
    global _proc
    if dashboard_up():
        return True
    dash = KIANJOBS_DIR / "dashboard.py"
    if not dash.exists():
        return False
    py = KIANJOBS_DIR / "venv" / "bin" / "python"
    py = str(py) if py.exists() else sys.executable
    out = open(log_path, "ab") if log_path else subprocess.DEVNULL
    _proc = subprocess.Popen([py, str(dash)], cwd=str(KIANJOBS_DIR), stdout=out, stderr=out)
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if dashboard_up():
            return True
        time.sleep(0.5)
    return dashboard_up()


def _post(path: str, payload: dict, timeout: float = 8.0) -> dict:
    req = _urlrequest.Request(
        BASE_URL + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with _urlrequest.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def trigger_scrape(mode: str = "fresh") -> dict:
    """Kick off a scrape in kian-jobs. mode: 'fresh' | 'from-file'."""
    return _post("/api/scrape", {"mode": mode})


def trigger_gimme(urls: list[str]) -> dict:
    """Run the per-URL deep-dive (fetch→score→tailor→PDF) for specific links."""
    return _post("/api/gimme", {"urls": urls})
