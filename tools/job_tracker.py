from __future__ import annotations

"""Excel-based job application tracker.

Schema (one row per posting, matches kian-jobs flow):
  | id | scored_at | title | company | url | match_score | reasoning |
  | resume_pdf | site | location | salary | date_posted |
  | status | applied_at | login_email | login_password | follow_up_at | notes |

Status values: PENDING → APPLIED → FOLLOW_UP / REJECTED / OFFER

File: ~/Documents/jobs/kian_jobs_tracker.xlsx
"""

import logging
from datetime import datetime
from pathlib import Path
from typing import Optional

log = logging.getLogger("kian.tools.job_tracker")

TRACKER_DIR = Path.home() / "Documents" / "jobs"
TRACKER_FILE = TRACKER_DIR / "kian_jobs_tracker.xlsx"

COLUMNS = [
    "id", "scored_at", "title", "company", "url",
    "match_score", "reasoning",
    "resume_pdf", "site", "location", "salary", "date_posted",
    "status", "applied_at",
    "login_email", "login_password",
    "follow_up_at", "notes",
]

STATUS_COLORS = {
    "PENDING":     "FFEB9C",  # yellow
    "APPLIED":     "C6EFCE",  # green
    "FOLLOW_UP":   "BDD7EE",  # blue
    "REJECTED":    "FFC7CE",  # red
    "OFFER":       "92D050",  # bright green
    "SKIPPED":     "D9D9D9",  # gray
}


def _ensure_workbook():
    """Create tracker file with headers if missing. Returns (wb, ws)."""
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Font, PatternFill

    TRACKER_DIR.mkdir(parents=True, exist_ok=True)
    if TRACKER_FILE.exists():
        wb = load_workbook(TRACKER_FILE)
        ws = wb.active
        return wb, ws

    wb = Workbook()
    ws = wb.active
    ws.title = "Postings"
    ws.append(COLUMNS)
    header_font = Font(bold=True)
    header_fill = PatternFill("solid", fgColor="305496")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
    # Sensible column widths
    widths = {"C": 30, "D": 22, "E": 50, "G": 60, "H": 40, "P": 30, "R": 40}
    for col, w in widths.items():
        ws.column_dimensions[col].width = w
    wb.save(TRACKER_FILE)
    return wb, ws


def _row_for_url(ws, url: str) -> Optional[int]:
    """Return 1-indexed row number if URL already tracked, else None."""
    for i, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        if len(row) >= 5 and row[4] == url:
            return i
    return None


def add_posting(posting: dict) -> int:
    """Add a posting if not already present. Returns the row number.

    posting keys consumed: title, company, url, match_score, reasoning,
    resume_pdf, site, location, salary, date_posted
    """
    wb, ws = _ensure_workbook()
    existing = _row_for_url(ws, posting.get("url", ""))
    if existing:
        log.info("posting already tracked at row %d: %s", existing, posting.get("title"))
        return existing

    next_id = ws.max_row  # since headers are row 1
    row = [
        next_id,
        datetime.now().strftime("%Y-%m-%d %H:%M"),
        posting.get("title", ""),
        posting.get("company", ""),
        posting.get("url", ""),
        round(float(posting.get("match_score") or 0), 1),
        (posting.get("reasoning") or "")[:300],
        posting.get("resume_pdf", ""),
        posting.get("site", ""),
        posting.get("location", ""),
        posting.get("salary", ""),
        str(posting.get("date_posted") or "")[:19],
        "PENDING",
        "",   # applied_at
        "",   # login_email
        "",   # login_password
        "",   # follow_up_at
        "",   # notes
    ]
    ws.append(row)
    _color_status(ws, ws.max_row, "PENDING")
    wb.save(TRACKER_FILE)
    log.info("tracked: %s @ %s (row %d)", posting.get("title"), posting.get("company"), ws.max_row)
    return ws.max_row


def update_status(url: str, status: str, notes: str = "") -> bool:
    """Mark a tracked posting's status. Stamps applied_at on APPLIED."""
    wb, ws = _ensure_workbook()
    r = _row_for_url(ws, url)
    if not r:
        log.warning("status update for unknown URL: %s", url)
        return False
    status_col = COLUMNS.index("status") + 1
    applied_col = COLUMNS.index("applied_at") + 1
    notes_col = COLUMNS.index("notes") + 1
    ws.cell(r, status_col, status)
    _color_status(ws, r, status)
    if status == "APPLIED":
        ws.cell(r, applied_col, datetime.now().strftime("%Y-%m-%d %H:%M"))
    if notes:
        ws.cell(r, notes_col, notes[:500])
    wb.save(TRACKER_FILE)
    return True


def save_login(url: str, email: str, password: str) -> bool:
    """Store login credentials for the site (used by the Simplify/Workday flow)."""
    wb, ws = _ensure_workbook()
    r = _row_for_url(ws, url)
    if not r:
        return False
    ws.cell(r, COLUMNS.index("login_email") + 1, email)
    ws.cell(r, COLUMNS.index("login_password") + 1, password)
    wb.save(TRACKER_FILE)
    return True


def get_pending(limit: Optional[int] = None) -> list[dict]:
    """Return all PENDING postings as dicts (newest first)."""
    wb, ws = _ensure_workbook()
    out = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        if len(row) < 13 or row[12] != "PENDING":
            continue
        out.append({col: row[i] if i < len(row) else "" for i, col in enumerate(COLUMNS)})
    out.sort(key=lambda r: r.get("scored_at") or "", reverse=True)
    return out[:limit] if limit else out


def count_by_status() -> dict:
    wb, ws = _ensure_workbook()
    counts: dict = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        if len(row) < 13:
            continue
        s = row[12] or "PENDING"
        counts[s] = counts.get(s, 0) + 1
    return counts


def _color_status(ws, row: int, status: str):
    from openpyxl.styles import PatternFill
    color = STATUS_COLORS.get(status, "FFFFFF")
    status_col = COLUMNS.index("status") + 1
    ws.cell(row, status_col).fill = PatternFill("solid", fgColor=color)
