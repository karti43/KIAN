from __future__ import annotations

"""Calendar agent — reads upcoming events from macOS Calendar.app via AppleScript.

Read-only by design (writing to Calendar needs more permission and risks
duplicating things). Lists events for today / this week.

First-run requires Terminal/iTerm to be granted Automation → Calendar in
System Settings → Privacy & Security. macOS will prompt the user the first
time the AppleScript runs.
"""

import logging
import re
import subprocess
from datetime import datetime, timedelta

from .base import Agent, AgentResult

log = logging.getLogger("kian.agents.calendar")


# Cache: avoid retrying Calendar.app if we already know permission's denied
_cal_unavailable: dict = {"value": False, "reason": ""}


def _osa(script: str, timeout: float = 8.0) -> tuple[bool, str]:
    try:
        r = subprocess.run(["osascript", "-e", script],
                            capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "(osascript timeout — Calendar permission may be missing)"
    if r.returncode != 0:
        return False, r.stderr.strip()
    return True, r.stdout.rstrip("\n")


def _list_events(days_ahead: int = 7) -> list[dict]:
    """Return events from all calendars in the next N days."""
    start = datetime.now()
    end = start + timedelta(days=days_ahead)
    # AppleScript dates use the system locale's short date format; safest
    # is to pass it as `current date` and `+ (N * days)`.
    script = f'''
    set startDate to (current date)
    set endDate to startDate + ({days_ahead} * days)
    set out to ""
    tell application "Calendar"
      repeat with cal in calendars
        try
          set evs to (every event of cal whose start date is greater than or equal to startDate and start date is less than or equal to endDate)
          repeat with ev in evs
            set out to out & (summary of ev) & "|||" & ((start date of ev) as string) & "|||" & (name of cal) & linefeed
          end repeat
        end try
      end repeat
    end tell
    return out
    '''
    # Short timeout — if Calendar permission's missing this hangs otherwise
    ok, raw = _osa(script, timeout=8.0)
    if not ok:
        _cal_unavailable["value"] = True
        _cal_unavailable["reason"] = raw[:100]
        raise RuntimeError(raw)
    events: list[dict] = []
    for line in raw.splitlines():
        parts = line.split("|||")
        if len(parts) < 3:
            continue
        events.append({
            "title": parts[0].strip(),
            "start": parts[1].strip(),
            "calendar": parts[2].strip(),
        })
    # Sort by start (string sort fine for our purposes — AppleScript dates
    # come out in a consistent locale form within one session)
    events.sort(key=lambda e: e["start"])
    return events


_TODAY_PATTERNS = ("today", "right now", "this afternoon", "this morning", "tonight")
_WEEK_PATTERNS = ("week", "next 7", "upcoming", "this week", "next week")
_NEXT_MEETING_PATTERNS = ("next meeting", "next event", "what's next on", "what is next on", "my next")


class CalendarAgent(Agent):
    name = "calendar"

    def run(self, user_text: str, recent, recalled) -> AgentResult:
        t = user_text.lower()
        if any(p in t for p in _NEXT_MEETING_PATTERNS):
            window = 7
        elif any(p in t for p in _TODAY_PATTERNS):
            window = 1
        elif any(p in t for p in _WEEK_PATTERNS):
            window = 7
        else:
            window = 7  # default

        # Bail fast if we already know Calendar's not available
        if _cal_unavailable["value"]:
            return AgentResult(direct_answer=(
                f"Calendar access isn't set up, the owner. {_cal_unavailable['reason']}\n"
                "Grant it: System Settings → Privacy & Security → Automation → "
                "Terminal (or iTerm) → enable Calendar."
            ))

        try:
            events = _list_events(days_ahead=window)
        except Exception as e:
            _cal_unavailable["value"] = True
            _cal_unavailable["reason"] = str(e)[:100]
            return AgentResult(direct_answer=(
                f"Calendar read failed: {e}. Probably a permission thing, boss.\n"
                "Grant it: System Settings → Privacy & Security → Automation → "
                "Terminal → enable Calendar."
            ))

        if not events:
            return AgentResult(
                direct_answer=(
                    f"Calendar's clear for the next {window} day(s), the owner. "
                    "Nothing on the books." if window > 1 else
                    "Nothing on the calendar today, boss."
                ),
                facts=["Calendar checked — no events in window"],
            )

        # Apply next-meeting filter
        if any(p in t for p in _NEXT_MEETING_PATTERNS):
            ev = events[0]
            return AgentResult(
                direct_answer=(
                    f"Next up: **{ev['title']}** ({ev['calendar']}) — {ev['start']}"
                )
            )

        lines = [f"Next {len(events)} event(s):"]
        for e in events[:15]:
            lines.append(f"  • {e['start']}  —  {e['title']}  [{e['calendar']}]")
        return AgentResult(
            direct_answer="\n".join(lines),
            facts=[f"Calendar shows {len(events)} events in next {window} day(s)"],
        )
