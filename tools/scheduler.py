from __future__ import annotations

"""launchd-backed scheduler.

Writes per-task .plist files to ~/Library/LaunchAgents and loads them with
`launchctl load`. Each scheduled task is just a `python kian.py --notify "<prompt>"`
invocation, so any prompt KIAN normally handles can be scheduled.
"""

import logging
import plistlib
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

log = logging.getLogger("kian.tools.scheduler")

LAUNCH_AGENTS_DIR = Path.home() / "Library" / "LaunchAgents"
KIAN_DIR = Path.home() / "KIAN"
LOG_DIR = KIAN_DIR / "logs"
LABEL_PREFIX = "com.kian."

DAYS = {
    "sunday": 0, "sun": 0,
    "monday": 1, "mon": 1,
    "tuesday": 2, "tue": 2, "tues": 2,
    "wednesday": 3, "wed": 3,
    "thursday": 4, "thu": 4, "thur": 4, "thurs": 4,
    "friday": 5, "fri": 5,
    "saturday": 6, "sat": 6,
}


# ── Schedule string parsing ────────────────────────────────────────────────

# Fuzzy times of day → a concrete (hour, minute) so people can say
# "every morning" instead of memorising "every day at 9am".
NAMED_TIMES = {
    "morning": (9, 0), "afternoon": (13, 0), "evening": (18, 0),
    "night": (21, 0), "noon": (12, 0), "midnight": (0, 0),
}
DEFAULT_DAILY_TIME = (9, 0)  # used when a daily/weekday task gives no time


def _parse_time(s: str) -> Optional[tuple[int, int]]:
    s = s.strip().lower().rstrip(".,")
    if s in NAMED_TIMES:
        return NAMED_TIMES[s]
    if s in ("noon",):
        return (12, 0)
    if s in ("midnight",):
        return (0, 0)
    m = re.match(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$", s)
    if not m:
        return None
    h, mn, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if not (0 <= h <= 23 and 0 <= mn <= 59):
        return None
    return (h, mn)


def parse_schedule(text: str) -> Optional[dict]:
    """Return a schedule dict, or None if unparseable.

    Shapes:
      {"type": "calendar", "intervals": [{Hour:..,Minute:..,Weekday:..}, ...]}
      {"type": "interval", "seconds": N}
    """
    t = text.lower().strip()

    # every morning/afternoon/evening/night  → daily at the named time
    m = re.search(r"(?:every|each)\s+(morning|afternoon|evening|night)", t)
    if m:
        hm = NAMED_TIMES[m.group(1)]
        return {"type": "calendar", "intervals": [{"Hour": hm[0], "Minute": hm[1]}]}

    # every weekday [at TIME]  (time optional → 9am default)
    m = re.search(rf"every\s+weekdays?(?:\s+(?:at\s+)?({_TIME}))?", t)
    if m:
        hm = _parse_time(m.group(1)) if m.group(1) else DEFAULT_DAILY_TIME
        if hm:
            return {
                "type": "calendar",
                "intervals": [{"Hour": hm[0], "Minute": hm[1], "Weekday": d} for d in range(1, 6)],
            }

    # every <day> [at TIME]  (time optional → 9am default)
    days_re = "|".join(DAYS.keys())
    m = re.search(rf"every\s+({days_re})s?(?:\s+(?:at\s+)?({_TIME}))?", t)
    if m:
        hm = _parse_time(m.group(2)) if m.group(2) else DEFAULT_DAILY_TIME
        if hm:
            return {
                "type": "calendar",
                "intervals": [{"Hour": hm[0], "Minute": hm[1], "Weekday": DAYS[m.group(1)]}],
            }

    # every day / daily / each day [at TIME]  (time optional → 9am default)
    m = re.search(rf"(?:every\s+day|each\s+day|daily)(?:\s+(?:at\s+)?({_TIME}))?", t)
    if m:
        hm = _parse_time(m.group(1)) if m.group(1) else DEFAULT_DAILY_TIME
        if hm:
            return {"type": "calendar", "intervals": [{"Hour": hm[0], "Minute": hm[1]}]}

    # every N minutes/hours
    m = re.search(r"every\s+(\d+)\s+(minutes?|hours?|mins?|hrs?)", t)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        if n <= 0:
            return None
        return {"type": "interval", "seconds": n * (60 if "min" in unit else 3600)}

    # in N minutes/hours — one-shot
    m = re.search(r"in\s+(\d+)\s+(minutes?|hours?|mins?|hrs?)", t)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        delta = timedelta(minutes=n) if "min" in unit else timedelta(hours=n)
        target = datetime.now() + delta
        return {
            "type": "calendar",
            "intervals": [{"Hour": target.hour, "Minute": target.minute,
                            "Day": target.day, "Month": target.month}],
            "once": True,
        }

    # tomorrow at TIME — one-shot
    m = re.search(r"tomorrow\s+at\s+((?:noon|midnight|[\d:apm]+))", t)
    if m:
        hm = _parse_time(m.group(1))
        if hm:
            target = datetime.now() + timedelta(days=1)
            return {
                "type": "calendar",
                "intervals": [{"Hour": hm[0], "Minute": hm[1],
                                "Day": target.day, "Month": target.month}],
                "once": True,
            }

    return None


# ── plist generation + launchctl ───────────────────────────────────────────

def _plist_payload(label: str, prompt: str, schedule: dict) -> dict:
    venv_python = KIAN_DIR / ".venv" / "bin" / "python"
    kian_py = KIAN_DIR / "kian.py"
    log_path = LOG_DIR / f"scheduled-{label}.log"
    err_path = LOG_DIR / f"scheduled-{label}.err"

    payload = {
        "Label": LABEL_PREFIX + label,
        "ProgramArguments": [str(venv_python), str(kian_py), "--notify", prompt],
        "WorkingDirectory": str(KIAN_DIR),
        "StandardOutPath": str(log_path),
        "StandardErrorPath": str(err_path),
        "RunAtLoad": False,
    }
    if schedule["type"] == "interval":
        payload["StartInterval"] = schedule["seconds"]
    else:
        intervals = schedule["intervals"]
        payload["StartCalendarInterval"] = intervals[0] if len(intervals) == 1 else intervals
    return payload


def create_schedule(label: str, prompt: str, schedule: dict) -> Path:
    LAUNCH_AGENTS_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    plist_path = LAUNCH_AGENTS_DIR / f"{LABEL_PREFIX}{label}.plist"
    payload = _plist_payload(label, prompt, schedule)
    with open(plist_path, "wb") as f:
        plistlib.dump(payload, f)
    # If a prior version is loaded, unload first (launchctl load is not idempotent)
    subprocess.run(["launchctl", "unload", str(plist_path)],
                    capture_output=True, check=False)
    res = subprocess.run(["launchctl", "load", str(plist_path)],
                          capture_output=True, text=True, check=False)
    if res.returncode != 0:
        log.warning("launchctl load failed: %s", res.stderr.strip())
    return plist_path


def list_schedules() -> list[dict]:
    if not LAUNCH_AGENTS_DIR.exists():
        return []
    out: list[dict] = []
    for plist in sorted(LAUNCH_AGENTS_DIR.glob(f"{LABEL_PREFIX}*.plist")):
        try:
            with open(plist, "rb") as f:
                data = plistlib.load(f)
        except Exception as e:
            log.warning("could not read %s: %s", plist, e)
            continue
        args = data.get("ProgramArguments", [])
        prompt = args[-1] if args else ""
        out.append({
            "label": data.get("Label", "").replace(LABEL_PREFIX, ""),
            "full_label": data.get("Label", ""),
            "prompt": prompt,
            "calendar": data.get("StartCalendarInterval"),
            "interval_seconds": data.get("StartInterval"),
            "path": str(plist),
        })
    return out


def remove_schedule(label: str) -> bool:
    if label.startswith(LABEL_PREFIX):
        label = label[len(LABEL_PREFIX):]
    plist_path = LAUNCH_AGENTS_DIR / f"{LABEL_PREFIX}{label}.plist"
    if not plist_path.exists():
        return False
    subprocess.run(["launchctl", "unload", str(plist_path)],
                    capture_output=True, check=False)
    plist_path.unlink()
    return True


# ── NL helpers used by the agent ───────────────────────────────────────────

# A time token: named ("morning"), or a clock time that MUST start with a
# digit ("9", "9:30am") so it can't swallow task words like "post"/"plan".
_TIME = r"(?:noon|midnight|morning|afternoon|evening|night|\d{1,2}(?::\d{2})?\s*(?:[ap]m)?)"
_AT = rf"(?:\s+(?:at\s+)?{_TIME})?"       # optional "at TIME" / "TIME"
_DAYS_RE = "|".join(DAYS.keys())

SCHEDULE_PATTERNS = [
    # Named part-of-day: "every morning", "each evening"
    rf"(?:every|each)\s+(?:morning|afternoon|evening|night){_AT}",
    # Weekday / specific day — time optional (defaults to 9am)
    rf"every\s+weekdays?{_AT}",
    rf"every\s+(?:{_DAYS_RE})s?{_AT}",
    # Every day / daily — time optional
    rf"(?:every\s+day|each\s+day|daily){_AT}",
    # Intervals + one-shots
    r"every\s+\d+\s+(?:minutes?|hours?|mins?|hrs?)",
    r"in\s+\d+\s+(?:minutes?|hours?|mins?|hrs?)",
    rf"tomorrow\s+at\s+{_TIME}",
]
_SCHEDULE_PATTERNS = SCHEDULE_PATTERNS  # backward compat


# Common preambles to strip from the task portion of a scheduling request.
_PREAMBLE_PATTERNS = [
    r"let'?s\s+(?:plan\s+)?(?:scheduling\s+|schedule\s+)?(?:tasks?\s+)?",
    r"plan\s+(?:scheduling\s+)?(?:tasks?\s+)?",
    r"please\s+",
    r"schedule:?\s*",
    r"scheduled?:?\s*",
    r"reminder:?\s*",
    r"remind\s+me\s+to\s+",
    r"task:?\s*",
    r"add\s+(?:a\s+)?(?:task|reminder|schedule):?\s*",
]


def has_schedule_pattern(text: str) -> bool:
    """Cheap pre-router check: True iff the text contains a recognised time/date pattern."""
    for pat in SCHEDULE_PATTERNS:
        if re.search(pat, text, re.IGNORECASE):
            return True
    return False


def extract_schedule_and_prompt(text: str) -> tuple[Optional[dict], str]:
    """Find a schedule phrase in `text` and return (schedule, remaining_prompt)."""
    for pat in SCHEDULE_PATTERNS:
        m = re.search(pat, text, re.IGNORECASE)
        if not m:
            continue
        sched = parse_schedule(m.group(0))
        if not sched:
            continue
        before, after = text[: m.start()], text[m.end():]
        prompt = (before + " " + after).strip(" ,.:")
        # Strip common scheduling preambles ("let's plan scheduling task", "remind me to", etc.)
        for preamble in _PREAMBLE_PATTERNS:
            prompt = re.sub(rf"^{preamble}", "", prompt, flags=re.IGNORECASE).strip(" ,.:")
        return sched, prompt
    return None, text


def label_from_prompt(prompt: str, taken: set[str]) -> str:
    """Generate a short URL-safe label from the prompt; ensure uniqueness."""
    base = "-".join(re.findall(r"[a-z0-9]+", prompt.lower())[:3]) or "task"
    label = base
    i = 2
    while label in taken:
        label = f"{base}-{i}"
        i += 1
    return label


def describe_schedule(s: dict) -> str:
    """Human description of a schedule dict (as returned by list_schedules)."""
    if s.get("interval_seconds"):
        n = s["interval_seconds"]
        if n % 3600 == 0:
            return f"every {n // 3600} hour(s)"
        if n % 60 == 0:
            return f"every {n // 60} minute(s)"
        return f"every {n} seconds"
    cal = s.get("calendar")
    if cal is None:
        return "(unknown schedule)"
    intervals = cal if isinstance(cal, list) else [cal]
    parts: list[str] = []
    for i in intervals:
        h = i.get("Hour"); mn = i.get("Minute"); wd = i.get("Weekday")
        d = i.get("Day"); mo = i.get("Month")
        when = f"{h:02d}:{mn:02d}" if h is not None and mn is not None else "?"
        # One-time fires have Day+Month set
        if d is not None and mo is not None:
            parts.append(f"once on {mo:02d}/{d:02d} at {when}")
        elif wd is not None:
            day_name = next((k for k, v in DAYS.items() if v == wd and len(k) > 3), str(wd))
            parts.append(f"{day_name} at {when}")
        else:
            parts.append(f"daily at {when}")
    return ", ".join(parts)


def describe_internal(sched: dict) -> str:
    """Human description of an INTERNAL schedule dict (the shape parse_schedule returns)."""
    if sched.get("type") == "interval":
        n = sched["seconds"]
        if n % 3600 == 0:
            return f"every {n // 3600} hour(s)"
        if n % 60 == 0:
            return f"every {n // 60} minute(s)"
        return f"every {n} seconds"
    intervals = sched.get("intervals", [])
    once = sched.get("once", False)
    parts: list[str] = []
    for i in intervals:
        h = i.get("Hour"); mn = i.get("Minute"); wd = i.get("Weekday")
        d = i.get("Day"); mo = i.get("Month")
        when = f"{h:02d}:{mn:02d}" if h is not None and mn is not None else "?"
        if once and d is not None and mo is not None:
            parts.append(f"once on {mo:02d}/{d:02d} at {when}")
        elif wd is not None:
            day_name = next((k for k, v in DAYS.items() if v == wd and len(k) > 3), str(wd))
            parts.append(f"{day_name} at {when}")
        else:
            parts.append(f"daily at {when}")
    return ", ".join(parts)
