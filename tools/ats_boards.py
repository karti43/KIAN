from __future__ import annotations

"""ATS board scraper — Greenhouse / Lever / Ashby PUBLIC JSON APIs.

Why this exists: JobSpy only scrapes aggregators (LinkedIn/Indeed/Glassdoor/
ZipRecruiter/Google), all of which fight bots. The cleanest job sources are the
company ATS boards themselves — and Greenhouse, Lever, and Ashby each expose a
FREE, no-auth, no-bot-blocking JSON API. KIAN can hit these all day.

Each returns posting-shaped dicts identical to jobspy_search.search_jobs so the
jobs agent can merge them with zero downstream changes:
  {site, job_url, title, company, location, description, date_posted,
   min_amount, max_amount, currency, interval, job_type, is_remote}

The catch: these APIs are per-company (you query a board token, not a global
search). So we ship a curated seed list of data/tech companies known to hire
remote + in the NY/NJ metro. Extend KIAN_ATS_COMPANIES to add your own.
"""

import concurrent.futures
import json
import logging
import os
import re
from datetime import datetime, timezone
from typing import Optional
from urllib import error, request

log = logging.getLogger("kian.tools.ats_boards")

_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) KIAN/1.0"
_TIMEOUT = 12

# ── Seed company boards (token, ats_platform) ───────────────────────────────
# token = the slug in the board URL, e.g. boards.greenhouse.io/<token>
# Curated toward data / analytics / SWE roles, remote-friendly, US.
_GREENHOUSE = [
    "stripe", "airbnb", "databricks", "coinbase", "dropbox", "instacart",
    "robinhood", "cloudflare", "gitlab", "asana", "figma", "brex", "plaid",
    "affirm", "doordash", "reddit", "twitch", "discord", "airtable", "ramp",
    "samsara", "benchling", "flexport", "gusto", "hashicorp", "sofi",
]
_LEVER = [
    "netflix", "spotify", "palantir", "leetcode", "kickstarter",
    "attentive", "verkada", "yugabyte", "shieldai", "matterport",
]
_ASHBY = [
    "openai", "ramp", "notion", "linear", "runwayml", "vanta", "clari",
    "posthog", "replit", "mercury", "hex", "modal",
]


def _http_json(url: str):
    req = request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    try:
        with request.urlopen(req, timeout=_TIMEOUT) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except (error.URLError, error.HTTPError, TimeoutError, json.JSONDecodeError) as e:
        log.debug("ATS fetch failed %s: %s", url, e)
        return None
    except Exception as e:  # noqa: BLE001 — never let one board kill the batch
        log.debug("ATS fetch error %s: %s", url, e)
        return None


def _strip_html(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"&[a-z]+;", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _match(term: str, title: str, *aux: str) -> bool:
    """Keyword match against a job. Matches TITLE + aux (team/department) only,
    NOT the description — every data company's JD says "data"/"python", which
    floods results. A hit needs the term (or its head noun) in the title/team.

    "data analyst" matches "Analyst, Data Platform" via the head-noun rule."""
    if not term:
        return True
    blob = (title + " " + " ".join(a or "" for a in aux)).lower()
    words = term.lower().split()
    if all(w in blob for w in words):        # all words present → strong match
        return True
    return len(words) > 1 and words[-1] in blob   # else require head noun


def _iso_to_dt(v) -> Optional[datetime]:
    if not v:
        return None
    try:
        if isinstance(v, (int, float)):  # lever = epoch millis
            return datetime.fromtimestamp(v / 1000, tz=timezone.utc)
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except Exception:
        return None


# ── Greenhouse ──────────────────────────────────────────────────────────────
def _greenhouse(token: str, term: str, remote_only: bool) -> list[dict]:
    data = _http_json(
        f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
    )
    if not data or "jobs" not in data:
        return []
    out = []
    for j in data["jobs"]:
        title = j.get("title", "")
        loc = (j.get("location") or {}).get("name", "")
        desc = _strip_html(j.get("content", ""))
        if not _match(term, title):
            continue
        is_remote = "remote" in (loc + " " + title).lower()
        if remote_only and not is_remote:
            continue
        out.append({
            "site": "greenhouse", "job_url": j.get("absolute_url", ""),
            "title": title, "company": token.replace("-", " ").title(),
            "location": loc, "description": desc[:8000],
            "date_posted": _iso_to_dt(j.get("updated_at")),
            "min_amount": None, "max_amount": None, "currency": None,
            "interval": None, "job_type": None, "is_remote": is_remote,
        })
    return out


# ── Lever ─────────────────────────────────────────────────────────────────
def _lever(token: str, term: str, remote_only: bool) -> list[dict]:
    data = _http_json(f"https://api.lever.co/v0/postings/{token}?mode=json")
    if not isinstance(data, list):
        return []
    out = []
    for j in data:
        title = j.get("text", "")
        cats = j.get("categories") or {}
        loc = cats.get("location", "") or ""
        desc = _strip_html(j.get("descriptionPlain") or j.get("description", ""))
        if not _match(term, title, cats.get("team", "")):
            continue
        is_remote = "remote" in (loc + " " + title + " " + cats.get("commitment", "")).lower()
        if remote_only and not is_remote:
            continue
        out.append({
            "site": "lever", "job_url": j.get("hostedUrl", ""),
            "title": title, "company": token.replace("-", " ").title(),
            "location": loc, "description": desc[:8000],
            "date_posted": _iso_to_dt(j.get("createdAt")),
            "min_amount": None, "max_amount": None, "currency": None,
            "interval": None, "job_type": cats.get("commitment"),
            "is_remote": is_remote,
        })
    return out


# ── Ashby ─────────────────────────────────────────────────────────────────
def _ashby(token: str, term: str, remote_only: bool) -> list[dict]:
    data = _http_json(
        f"https://api.ashbyhq.com/posting-api/job-board/{token}?includeCompensation=true"
    )
    if not data or "jobs" not in data:
        return []
    out = []
    for j in data["jobs"]:
        title = j.get("title", "")
        loc = j.get("location", "") or ""
        desc = _strip_html(j.get("descriptionPlain") or j.get("description", ""))
        if not _match(term, title, j.get("department", ""), j.get("team", "")):
            continue
        is_remote = bool(j.get("isRemote")) or "remote" in (loc + " " + title).lower()
        if remote_only and not is_remote:
            continue
        out.append({
            "site": "ashby", "job_url": j.get("jobUrl") or j.get("applyUrl", ""),
            "title": title, "company": token.replace("-", " ").title(),
            "location": loc, "description": desc[:8000],
            "date_posted": _iso_to_dt(j.get("publishedAt")),
            "min_amount": None, "max_amount": None, "currency": None,
            "interval": None, "job_type": j.get("employmentType"),
            "is_remote": is_remote,
        })
    return out


def _custom_companies() -> dict[str, list[str]]:
    """KIAN_ATS_COMPANIES='greenhouse:acme,lever:foo,ashby:bar' → merge in."""
    raw = os.environ.get("KIAN_ATS_COMPANIES", "").strip()
    extra: dict[str, list[str]] = {"greenhouse": [], "lever": [], "ashby": []}
    for item in raw.split(","):
        item = item.strip()
        if ":" not in item:
            continue
        plat, token = item.split(":", 1)
        plat, token = plat.strip().lower(), token.strip()
        if plat in extra and token:
            extra[plat].append(token)
    return extra


def search_ats_boards(
    search_term: str,
    is_remote: bool = False,
    results_wanted: int = 40,
    max_workers: int = 8,
) -> list[dict]:
    """Scrape Greenhouse + Lever + Ashby public APIs concurrently, keyword
    filtered. Never raises — returns [] on total failure so the jobs agent can
    always fall through to JobSpy."""
    extra = _custom_companies()
    tasks = (
        [(_greenhouse, t) for t in _GREENHOUSE + extra["greenhouse"]]
        + [(_lever, t) for t in _LEVER + extra["lever"]]
        + [(_ashby, t) for t in _ASHBY + extra["ashby"]]
    )
    out: list[dict] = []
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
            futs = {ex.submit(fn, tok, search_term, is_remote): tok for fn, tok in tasks}
            for fut in concurrent.futures.as_completed(futs, timeout=_TIMEOUT * 2 + 5):
                try:
                    out.extend(fut.result() or [])
                except Exception as e:  # noqa: BLE001
                    log.debug("board %s failed: %s", futs[fut], e)
    except Exception as e:  # noqa: BLE001 — pool/timeout errors
        log.warning("ats_boards batch error: %s", e)

    # De-dupe by URL, preferring postings that carry a real description.
    seen, by_site = set(), {"greenhouse": [], "lever": [], "ashby": []}
    for p in sorted(out, key=lambda x: len(x.get("description", "")), reverse=True):
        u = p.get("job_url")
        if u and u not in seen:
            seen.add(u)
            by_site.setdefault(p.get("site", "?"), []).append(p)

    # Round-robin across platforms so one board can't crowd out the others.
    deduped, i = [], 0
    while len(deduped) < results_wanted:
        added = False
        for site in ("greenhouse", "lever", "ashby"):
            if i < len(by_site.get(site, [])):
                deduped.append(by_site[site][i])
                added = True
                if len(deduped) >= results_wanted:
                    break
        if not added:
            break
        i += 1
    log.info("ats_boards: %d postings across greenhouse/lever/ashby for %r",
             len(deduped), search_term)
    return deduped
