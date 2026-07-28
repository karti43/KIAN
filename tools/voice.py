from __future__ import annotations

"""macOS text-to-speech via the built-in `say` command.

Default voice: Tom (American male). Voice can be changed at runtime by
setting KIAN_VOICE env var. KIAN_VOICE=Daniel for British male etc.
"""

import logging
import os
import re
import shutil
import subprocess

log = logging.getLogger("kian.tools.voice")

DEFAULT_VOICE = os.environ.get("KIAN_VOICE", "Tom")
DEFAULT_RATE = int(os.environ.get("KIAN_VOICE_RATE", "200"))  # wpm

# Strip rich markup, code blocks, panel borders, etc. before speaking
_MD_BOLD = re.compile(r"\*\*(.+?)\*\*")
_MD_CODE = re.compile(r"`([^`]+)`")
_MD_URL = re.compile(r"\bhttps?://\S+")
_BOX_CHARS = re.compile(r"[╭╮╰╯│─┌┐└┘├┤┬┴┼]+")
_BULLET = re.compile(r"^\s*[•✓✗*-]\s*", re.MULTILINE)


def _say_available() -> bool:
    return shutil.which("say") is not None


def clean_for_speech(text: str, max_chars: int = 600) -> str:
    """Strip markdown/box-drawing/URLs and trim to a short utterance."""
    t = text or ""
    t = _MD_BOLD.sub(r"\1", t)
    t = _MD_CODE.sub(r"\1", t)
    t = _MD_URL.sub("link", t)
    t = _BOX_CHARS.sub("", t)
    t = _BULLET.sub("", t)
    # Collapse newlines/whitespace
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > max_chars:
        t = t[: max_chars - 1].rstrip() + "…"
    return t


def speak(text: str, voice: str = DEFAULT_VOICE, rate: int = DEFAULT_RATE,
            blocking: bool = False) -> bool:
    """Speak text via `say -v <voice>`. Returns True on success.

    By default runs non-blocking (your reply still prints + speaks in parallel).
    """
    if not text or not text.strip():
        return False
    if not _say_available():
        log.warning("`say` not available — voice disabled")
        return False
    cleaned = clean_for_speech(text)
    if not cleaned:
        return False
    try:
        args = ["say", "-v", voice, "-r", str(rate), cleaned]
        if blocking:
            subprocess.run(args, check=False, timeout=30)
        else:
            subprocess.Popen(args)
        return True
    except (subprocess.SubprocessError, OSError) as e:
        log.warning("say failed: %s", e)
        return False


def stop_speaking() -> None:
    """Kill any in-flight `say` process. Safe no-op if none running."""
    try:
        subprocess.run(["killall", "say"], check=False, capture_output=True, timeout=2)
    except Exception:
        pass


def available_voices() -> list[str]:
    """Return list of installed TTS voice names."""
    if not _say_available():
        return []
    try:
        r = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=5)
    except Exception:
        return []
    voices = []
    for line in r.stdout.splitlines():
        m = re.match(r"^(\S+)", line)
        if m:
            voices.append(m.group(1))
    return voices
