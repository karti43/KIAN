from __future__ import annotations

"""KIAN Autopilot — the autonomous job loop (100% local).

One cycle: search the target roles across the OPEN job boards → score each vs
the resume → de-dupe against the tracker → store new ones as 'queued'. Runs on
demand or on a schedule (launchd), unprompted. You then review the queue and
approve; tailoring/drafting happens on approval.

Honest ceiling: fetch + rank + track + queue is fully autonomous. Actually
submitting on anti-bot sites needs your one tap — no tool passes those legally.
"""

import json
import logging
from pathlib import Path

from tools import tracker
from tools.remote_boards import search as board_search

from .events import bus

log = logging.getLogger("kian.autopilot")

_CONFIG = Path(__file__).resolve().parent.parent / "data" / "autopilot.json"
_DEFAULT = {
    "roles": ["data analyst", "data scientist", "business analyst"],
    "locations": ["remote"],
    "per_role": 8,
}


def load_config() -> dict:
    if _CONFIG.exists():
        try:
            cfg = json.loads(_CONFIG.read_text())
            return {**_DEFAULT, **cfg}
        except Exception as e:
            log.warning("bad autopilot.json: %s", e)
    return dict(_DEFAULT)


def save_config(cfg: dict) -> dict:
    merged = {**load_config(), **cfg}
    _CONFIG.write_text(json.dumps(merged, indent=2))
    return merged


def _score(role: str, job: dict) -> float:
    """Cheap, local relevance score 0-1: how much of the role appears in the
    job title (the boards already pre-filter, this ranks within)."""
    words = [w for w in role.lower().split() if len(w) > 2]
    if not words:
        return 0.5
    title = (job.get("title") or "").lower()
    hits = sum(1 for w in words if w in title)
    return round(hits / len(words), 2)


class Autopilot:
    def __init__(self, orchestrator=None):
        self.orch = orchestrator

    def run_cycle(self) -> dict:
        """One autonomous pass. Returns a summary dict."""
        cfg = load_config()
        roles = cfg.get("roles", [])
        bus.emit("system", f"Autopilot cycle: hunting {len(roles)} role(s)…")
        found, added = 0, 0
        for role in roles:
            bus.emit("agent", f"autopilot: searching '{role}'", phase="start", agent="autopilot")
            try:
                hits = board_search(role, limit=int(cfg.get("per_role", 8)))
            except Exception as e:
                log.warning("board search '%s' failed: %s", role, e)
                hits = []
            for h in hits:
                h["score"] = _score(role, h)
                found += 1
                if tracker.add_job(h):
                    added += 1
            bus.emit("agent", f"autopilot: '{role}' → {len(hits)} hits",
                     phase="done", agent="autopilot")

        queued = tracker.list_jobs("queued", limit=8)
        counts = tracker.counts()
        bus.emit("answer", f"Autopilot done: +{added} new, {counts.get('queued',0)} queued")
        summary = {
            "found": found, "added": added, "counts": counts,
            "top": queued, "roles": roles,
        }
        log.info("autopilot cycle: found=%d added=%d counts=%s", found, added, counts)
        return summary

    def digest(self) -> str:
        """Human-readable digest of the current queue."""
        cfg = load_config()
        s = self.run_cycle()
        lines = [f"🤖 **Autopilot** — hunted {', '.join(cfg['roles'])}",
                 f"Found {s['found']}, added {s['added']} new. "
                 f"Queue: {s['counts'].get('queued', 0)} ready to review.\n"]
        for j in s["top"][:8]:
            lines.append(f"• [{j['score']}] **{j['title']}** — {j['company']} ({j['source']})\n  {j['url']}")
        lines.append("\nReview & approve in the **Autopilot** tab.")
        return "\n".join(lines)
