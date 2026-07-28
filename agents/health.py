from __future__ import annotations

"""Health agent — REAL structured logging with a proper schema.

Previously: stored health entries as text-blob memory facts ("[health water
2026-05-26] 16 oz"). Summaries were LLM-imagined from those blobs.

Now: dedicated `health_log` table with proper columns. Summaries are arithmetic.
"""

import logging
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from .base import Agent, AgentResult

log = logging.getLogger("kian.agents.health")

DB_PATH = Path.home() / "KIAN" / "data" / "kian.db"


def _ensure_table(db_path: Path = DB_PATH):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS health_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            type TEXT NOT NULL,
            value REAL NOT NULL,
            unit TEXT NOT NULL,
            raw_text TEXT
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_health_ts ON health_log(ts)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_health_type ON health_log(type)")
    conn.commit()
    conn.close()


# Match patterns — return list of (type, value, unit) tuples
WATER_RE = re.compile(
    r"\b(?:drank|had|drink)\s+(\d+(?:\.\d+)?)\s*(oz|ml|cups?|glasses?|liters?|l)\b",
    re.I,
)
SLEEP_RE = re.compile(r"\bslept?\s+(\d+(?:\.\d+)?)\s*(hours?|hrs?|h)\b", re.I)
WALK_RE = re.compile(
    r"\b(?:walked|ran|jogged|cycled|biked)\s+(\d+(?:\.\d+)?)\s*(miles?|mi|km|kilometers?|steps?)\b",
    re.I,
)
WEIGHT_RE = re.compile(
    r"\b(?:weigh(?:ed)?|weight)\s+(\d+(?:\.\d+)?)\s*(lbs?|pounds?|kg|kilograms?)\b",
    re.I,
)


def _normalize_unit(unit: str) -> str:
    u = unit.lower().rstrip(".")
    aliases = {
        "hr": "h", "hrs": "h", "hour": "h", "hours": "h",
        "mi": "mi", "mile": "mi", "miles": "mi",
        "km": "km", "kilometer": "km", "kilometers": "km",
        "lb": "lb", "lbs": "lb", "pound": "lb", "pounds": "lb",
        "kg": "kg", "kilogram": "kg", "kilograms": "kg",
        "cup": "cup", "cups": "cup",
        "glass": "glass", "glasses": "glass",
        "liter": "l", "liters": "l", "l": "l",
    }
    return aliases.get(u, u)


def _parse_entries(text: str) -> list[tuple[str, float, str]]:
    """Pull (type, value, unit) tuples from natural-language input."""
    out: list[tuple[str, float, str]] = []
    for m in WATER_RE.finditer(text):
        out.append(("water", float(m.group(1)), _normalize_unit(m.group(2))))
    for m in SLEEP_RE.finditer(text):
        out.append(("sleep", float(m.group(1)), _normalize_unit(m.group(2))))
    for m in WALK_RE.finditer(text):
        out.append(("activity", float(m.group(1)), _normalize_unit(m.group(2))))
    for m in WEIGHT_RE.finditer(text):
        out.append(("weight", float(m.group(1)), _normalize_unit(m.group(2))))
    return out


def _store(entries: list[tuple[str, float, str]], raw_text: str,
            db_path: Path = DB_PATH) -> int:
    _ensure_table(db_path)
    conn = sqlite3.connect(str(db_path))
    ts = datetime.now().timestamp()
    for typ, val, unit in entries:
        conn.execute(
            "INSERT INTO health_log(ts, type, value, unit, raw_text) VALUES(?,?,?,?,?)",
            (ts, typ, val, unit, raw_text[:300]),
        )
    conn.commit()
    conn.close()
    return len(entries)


def _summary(days: int, db_path: Path = DB_PATH) -> dict:
    """Return totals/averages per type over the last N days."""
    _ensure_table(db_path)
    cutoff = (datetime.now() - timedelta(days=days)).timestamp()
    conn = sqlite3.connect(str(db_path))
    out: dict = {"days": days, "by_type": {}}
    cur = conn.execute(
        "SELECT type, value, unit, ts FROM health_log WHERE ts >= ? ORDER BY ts",
        (cutoff,),
    )
    rows = cur.fetchall()
    conn.close()
    for typ, val, unit, ts in rows:
        bucket = out["by_type"].setdefault(typ, {"entries": 0, "sum_by_unit": {},
                                                    "first_ts": ts, "last_ts": ts})
        bucket["entries"] += 1
        bucket["sum_by_unit"].setdefault(unit, 0.0)
        bucket["sum_by_unit"][unit] += val
        bucket["last_ts"] = ts
    return out


def _today_summary(db_path: Path = DB_PATH) -> dict:
    _ensure_table(db_path)
    start = datetime.combine(date.today(), datetime.min.time()).timestamp()
    conn = sqlite3.connect(str(db_path))
    cur = conn.execute(
        "SELECT type, value, unit FROM health_log WHERE ts >= ? ORDER BY ts",
        (start,),
    )
    out: dict = {}
    for typ, val, unit in cur.fetchall():
        b = out.setdefault(typ, {})
        b.setdefault(unit, 0.0)
        b[unit] += val
    conn.close()
    return out


class HealthAgent(Agent):
    name = "health"

    def run(self, user_text: str, recent, recalled) -> AgentResult:
        t = user_text.strip()
        tl = t.lower()

        # 1. If the message contains loggable entries, store them
        entries = _parse_entries(t)
        if entries:
            n = _store(entries, raw_text=t)
            summary_line = ", ".join(f"{v:g} {u} {ty}" for ty, v, u in entries)
            return AgentResult(
                direct_answer=f"Logged {n} entry, the owner: {summary_line}",
                facts=[],  # keep these in the dedicated table, not memory
            )

        # 2. Recall — today / this week
        if "today" in tl and any(w in tl for w in ("water", "sleep", "walk", "weight", "health")):
            today = _today_summary()
            if not today:
                return AgentResult(direct_answer="Nothing logged today yet, bro.")
            lines = ["Today so far:"]
            for typ, by_unit in today.items():
                bits = ", ".join(f"{v:g} {u}" for u, v in by_unit.items())
                lines.append(f"  • {typ}: {bits}")
            return AgentResult(direct_answer="\n".join(lines))

        if "weekly" in tl or "this week" in tl or "past 7" in tl or "week summary" in tl:
            summary = _summary(days=7)
            if not summary["by_type"]:
                return AgentResult(direct_answer="No health logs in the past 7 days.")
            lines = ["Last 7 days:"]
            for typ, bucket in summary["by_type"].items():
                bits = ", ".join(f"{v:g} {u}" for u, v in bucket["sum_by_unit"].items())
                lines.append(f"  • {typ}: {bits}  ({bucket['entries']} entries)")
            return AgentResult(direct_answer="\n".join(lines))

        # 3. Help
        return AgentResult(direct_answer=(
            "Health logging works on natural language, the owner. Try:\n"
            "  • 'drank 32 oz water'\n"
            "  • 'slept 7 hours'\n"
            "  • 'walked 3 miles'\n"
            "  • 'weighed 160 lbs'\n"
            "Then ask 'how much water did I drink today' or 'weekly health summary'."
        ))
