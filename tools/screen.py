from __future__ import annotations

"""Read what's on the owner's screen via macOS screencapture + Apple Vision OCR.

Fully local, offline. Returns the on-screen text (in reading order) so the
planner can answer questions about whatever he's looking at. Also returns each
line's bounding box — the foundation for click-automation later.
"""

import logging
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

log = logging.getLogger("kian.tools.screen")

_PERMISSION_HINT = (
    "macOS blocked the screenshot — grant Screen Recording permission: "
    "System Settings → Privacy & Security → Screen Recording → enable the app "
    "you run KIAN from (Terminal / iTerm / Python), then restart it."
)


def capture(region: Optional[tuple[int, int, int, int]] = None) -> Optional[Path]:
    """Screenshot the whole screen (or a region x,y,w,h) to a temp PNG.
    Returns the path, or None if capture failed (e.g. missing permission)."""
    out = Path(tempfile.gettempdir()) / "kian_screen.png"
    cmd = ["screencapture", "-x"]  # -x = no shutter sound
    if region:
        x, y, w, h = region
        cmd += ["-R", f"{x},{y},{w},{h}"]
    cmd.append(str(out))
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    except Exception as e:
        log.warning("screencapture failed: %s", e)
        return None
    # screencapture writes the error to stderr but still exits 0 sometimes.
    if not out.exists() or out.stat().st_size < 1000 or "could not create image" in (r.stderr or "").lower():
        log.warning("screencapture produced no image (stderr=%s)", r.stderr.strip())
        return None
    return out


def ocr_image(path: str) -> dict:
    """OCR any existing image file via Apple Vision. Returns {ok, text, lines}.
    Does NOT delete the file (caller decides)."""
    p = Path(path)
    if not p.exists():
        return {"ok": False, "text": "", "lines": [], "error": "file not found"}
    try:
        from ocrmac import ocrmac
    except Exception:
        return {"ok": False, "text": "", "lines": [],
                "error": "OCR engine missing — run: .venv/bin/pip install ocrmac"}
    try:
        raw = ocrmac.OCR(str(p), framework="vision",
                         recognition_level="accurate").recognize()
    except Exception as e:
        log.exception("OCR failed")
        return {"ok": False, "text": "", "lines": [], "error": f"OCR failed: {e}"}
    lines = []
    for text, conf, box in raw:
        x, y, w, h = box
        lines.append({"text": text, "conf": round(float(conf), 2),
                      "box": [round(v, 4) for v in box], "_y": y, "_x": x})
    lines.sort(key=lambda l: (-round(l["_y"], 2), l["_x"]))
    for l in lines:
        l.pop("_y", None)
        l.pop("_x", None)
    return {"ok": True, "text": "\n".join(l["text"] for l in lines), "lines": lines}


def read_screen(region: Optional[tuple[int, int, int, int]] = None) -> dict:
    """Capture the screen + OCR. Returns {ok, text, lines, error?}."""
    img = capture(region)
    if img is None:
        return {"ok": False, "text": "", "lines": [], "error": _PERMISSION_HINT}
    result = ocr_image(str(img))
    # Privacy: the screenshot is deleted the instant it's been read.
    try:
        img.unlink(missing_ok=True)
    except Exception:
        pass
    return result
