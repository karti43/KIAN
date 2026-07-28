from __future__ import annotations

"""Application tracker — a real SQLite table (not the fragile Excel).

Every job KIAN's autopilot finds is stored here with a status it moves through:
    queued → prepared → applied → rejected / skipped
De-duped by URL so repeated cycles never create noise.
"""

import logging
import sqlite3
import time
from pathlib import Path
from typing import Optional

log = logging.getLogger("kian.tools.tracker")

DB = Path(__file__).resolve().parent.parent / "data" / "kian.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT UNIQUE NOT NULL,
    title TEXT, company TEXT, source TEXT, location TEXT,
    score REAL DEFAULT 0,
    status TEXT DEFAULT 'queued',
    notes TEXT DEFAULT '',
    created_ts REAL, updated_ts REAL
);
CREATE INDEX IF NOT EXISTS idx_app_status ON applications(status);
"""

STATUSES = ("queued", "prepared", "applied", "rejected", "skipped")


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(str(DB))
    c.row_factory = sqlite3.Row
    c.executescript(_SCHEMA)
    return c


def add_job(job: dict) -> bool:
    """Insert a found job (status=queued). Returns True if newly added,
    False if the URL was already tracked."""
    url = (job.get("url") or "").strip()
    if not url:
        return False
    now = time.time()
    try:
        with _conn() as c:
            c.execute(
                "INSERT OR IGNORE INTO applications"
                "(url,title,company,source,location,score,status,created_ts,updated_ts)"
                " VALUES(?,?,?,?,?,?, 'queued', ?, ?)",
                (url, job.get("title", ""), job.get("company", ""),
                 job.get("source", ""), job.get("location", ""),
                 float(job.get("score", 0) or 0), now, now))
            return c.total_changes > 0
    except Exception as e:
        log.warning("add_job failed: %s", e)
        return False


def list_jobs(status: Optional[str] = None, limit: int = 100) -> list[dict]:
    with _conn() as c:
        if status:
            rows = c.execute(
                "SELECT * FROM applications WHERE status=? ORDER BY score DESC, id DESC LIMIT ?",
                (status, limit)).fetchall()
        else:
            rows = c.execute(
                "SELECT * FROM applications ORDER BY "
                "CASE status WHEN 'queued' THEN 0 WHEN 'prepared' THEN 1 ELSE 2 END, "
                "score DESC, id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def set_status(url: str, status: str, notes: Optional[str] = None) -> bool:
    if status not in STATUSES:
        return False
    with _conn() as c:
        if notes is None:
            cur = c.execute("UPDATE applications SET status=?, updated_ts=? WHERE url=?",
                            (status, time.time(), url))
        else:
            cur = c.execute("UPDATE applications SET status=?, notes=?, updated_ts=? WHERE url=?",
                            (status, notes, time.time(), url))
        return cur.rowcount > 0


def counts() -> dict:
    with _conn() as c:
        rows = c.execute("SELECT status, COUNT(*) n FROM applications GROUP BY status").fetchall()
    return {r["status"]: r["n"] for r in rows}
