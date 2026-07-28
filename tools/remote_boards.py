from __future__ import annotations

"""Fetch jobs from remote boards that expose OPEN, bot-free JSON APIs.

Most of the owner's portal list needs logins or has bot protection (see
data/portals.json for the full categorised map). These two are genuinely open
and return real, applyable postings immediately — so KIAN uses them directly.
"""

import json
import logging
import urllib.parse
import urllib.request

log = logging.getLogger("kian.tools.remote_boards")

_UA = {"User-Agent": "Mozilla/5.0 (Macintosh) KIAN/1.0"}


def _get(url: str, timeout: float = 12.0) -> str:
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _remotive(query: str, limit: int) -> list[dict]:
    q = urllib.parse.quote(query)
    data = json.loads(_get(f"https://remotive.com/api/remote-jobs?search={q}&limit={limit}"))
    out = []
    for j in data.get("jobs", [])[:limit]:
        out.append({
            "title": j.get("title", ""),
            "company": j.get("company_name", ""),
            "url": j.get("url", ""),
            "location": j.get("candidate_required_location", "Remote"),
            "source": "remotive.io",
        })
    return out


def _remoteok(query: str, limit: int) -> list[dict]:
    data = json.loads(_get("https://remoteok.com/api"))
    ql = query.lower()
    out = []
    for j in data:
        pos = j.get("position") or j.get("title")
        if not pos:
            continue
        hay = (pos + " " + " ".join(j.get("tags", []))).lower()
        if ql and not any(w in hay for w in ql.split()):
            continue
        out.append({
            "title": pos,
            "company": j.get("company", ""),
            "url": j.get("url") or j.get("apply_url", ""),
            "location": j.get("location") or "Remote",
            "source": "remoteok.com",
        })
        if len(out) >= limit:
            break
    return out


def search(query: str, limit: int = 8) -> list[dict]:
    """Search the open remote boards. Returns [] on any failure (best-effort).
    Relevance-filters by title, since some board APIs ignore the search term."""
    # fetch extra, then filter down to real title matches
    results: list[dict] = []
    for fn in (_remoteok,):  # remotive.com removed per user request
        try:
            results += fn(query, limit * 4)
        except Exception as e:
            log.warning("%s failed: %s", fn.__name__, e)

    keywords = [w for w in query.lower().split() if len(w) >= 3]
    def _relevant(r: dict) -> bool:
        if not keywords:
            return True
        title = r["title"].lower()
        return any(k in title for k in keywords)

    seen, matched, fallback = set(), [], []
    for r in results:
        if not r["url"] or r["url"] in seen:
            continue
        seen.add(r["url"])
        (matched if _relevant(r) else fallback).append(r)
    # Prefer title matches; only pad with others if we have too few.
    out = matched[:limit]
    if len(out) < 3:
        out += fallback[: 3 - len(out)]
    return out
