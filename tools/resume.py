from __future__ import annotations

"""Resume loader. Searches a few common paths for `resume.json`.

Search order (first existing wins):
1. ~/KIAN/data/resume.json    — KIAN's canonical location
2. ~/Documents/resume.json    — user's main docs folder
3. ~/Documents/resume/resume.json  — folder-style
4. ~/Desktop/resume.json      — quick-access

PDF and docx resumes are NOT supported yet (would need an install). Only JSON.
"""

import json
from pathlib import Path
from typing import Any, Optional

HOME = Path.home()

# Ordered list of paths to try. First match wins.
DEFAULT_SEARCH_PATHS: list[Path] = [
    HOME / "KIAN" / "data" / "resume.json",
    HOME / "Documents" / "resume.json",
    HOME / "Documents" / "resume" / "resume.json",
    HOME / "Desktop" / "resume.json",
]

REQUIRED_KEYS = ("email",)
RECOMMENDED_KEYS = ("first_name", "last_name", "phone")


class ResumeError(Exception):
    pass


def find_resume(extra_paths: Optional[list[Path]] = None) -> Optional[Path]:
    """Return the first existing resume.json from the search list, or None."""
    for p in (extra_paths or []) + DEFAULT_SEARCH_PATHS:
        if p.exists() and p.is_file():
            return p
    return None


def load_resume(path: Optional[Path] = None) -> dict[str, Any]:
    if path is None:
        path = find_resume()
    if path is None:
        searched = "\n  ".join(f"- {p}" for p in DEFAULT_SEARCH_PATHS)
        raise ResumeError(
            "No resume.json found in any of:\n  "
            f"{searched}\n\n"
            "Create one at any of those paths. The shipped "
            "data/resume.example.json shows the format."
        )
    if not Path(path).exists():
        raise ResumeError(f"resume not found at {path}")
    try:
        data = json.loads(Path(path).read_text())
    except json.JSONDecodeError as e:
        raise ResumeError(f"resume.json at {path} is not valid JSON: {e}") from e
    missing = [k for k in REQUIRED_KEYS if not data.get(k)]
    if missing:
        raise ResumeError(f"resume.json missing required fields: {missing}")
    # Flatten list values to comma-joined strings for text-field use
    flat: dict[str, Any] = {}
    for k, v in data.items():
        if isinstance(v, list):
            flat[k] = ", ".join(str(x) for x in v)
        elif isinstance(v, (str, int, float, bool)):
            flat[k] = str(v)
        # skip nested dicts for now (e.g. structured experience entries)
    return flat
