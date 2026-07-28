from __future__ import annotations

"""JobSpy wrapper — concurrent scrape of LinkedIn / Indeed / Glassdoor /
ZipRecruiter / Google Jobs. Returns structured postings, not URLs.

Why: replaces the DDG-search + Indeed-drilldown dance with a single call that
gives us the actual job description, salary, post date, and company — all the
fields we need to score against the owner's resume.
"""

import logging
from typing import Optional

log = logging.getLogger("kian.tools.jobspy_search")

DEFAULT_SITES = ["linkedin", "indeed", "glassdoor", "zip_recruiter"]


def search_jobs(
    search_term: str,
    location: Optional[str] = None,
    hours_old: int = 24,
    sites: Optional[list[str]] = None,
    results_wanted: int = 25,
    country_indeed: str = "usa",
    is_remote: bool = False,
) -> list[dict]:
    """Scrape job postings across sites concurrently. Returns:

    [{
      'site':         'linkedin'|'indeed'|...
      'job_url':      str
      'title':        str
      'company':      str
      'location':     str
      'description':  str  # MARKDOWN — the actual JD we score against
      'date_posted':  datetime|None
      'min_amount':   float|None
      'max_amount':   float|None
      'currency':     str|None
      'interval':     'hourly'|'yearly'|...
      'job_type':     str|None
      'is_remote':    bool|None
    }, ...]

    Raises RuntimeError if jobspy itself fails (caller can fall back).
    """
    try:
        from jobspy import scrape_jobs
    except ImportError as e:
        raise RuntimeError(
            "python-jobspy not installed. Run: pip install -U python-jobspy"
        ) from e

    used_sites = sites or DEFAULT_SITES
    log.info("jobspy: searching %s for %r in %r (last %dh)",
             used_sites, search_term, location, hours_old)

    try:
        df = scrape_jobs(
            site_name=used_sites,
            search_term=search_term,
            location=location,
            hours_old=hours_old,
            results_wanted=results_wanted,
            country_indeed=country_indeed,
            is_remote=is_remote,
            description_format="markdown",
            # Linkedin description requires an extra request per posting —
            # ON because we score against the full JD downstream.
            linkedin_fetch_description=True,
            verbose=0,
        )
    except Exception as e:
        log.warning("jobspy.scrape_jobs raised: %s", e)
        raise RuntimeError(f"jobspy failed: {e}") from e

    if df is None or len(df) == 0:
        return []

    # Convert DataFrame → list[dict], normalize column names that vary by version
    records = df.to_dict("records")
    out: list[dict] = []
    for r in records:
        # Some JobSpy versions return NaN for missing fields; coerce to None
        clean = {}
        for k, v in r.items():
            try:
                import math
                if isinstance(v, float) and math.isnan(v):
                    clean[k] = None
                    continue
            except Exception:
                pass
            clean[k] = v
        # Skip if no URL — can't apply without it
        if not clean.get("job_url"):
            continue
        out.append(clean)

    return out


def coerce_to_jd_text(posting: dict, max_chars: int = 8000) -> str:
    """Build the text we'll feed to the scorer + tailorer.
    Combines title + company + location + description for max signal."""
    parts = []
    if posting.get("title"):
        parts.append(f"Title: {posting['title']}")
    if posting.get("company"):
        parts.append(f"Company: {posting['company']}")
    if posting.get("location"):
        parts.append(f"Location: {posting['location']}")
    if posting.get("description"):
        parts.append(posting["description"])
    return "\n\n".join(parts)[:max_chars]


def format_compensation(posting: dict) -> str:
    """Human comp string: '$130k-$160k', '$75/hr', or '' if unknown."""
    lo = posting.get("min_amount")
    hi = posting.get("max_amount")
    if not lo and not hi:
        return ""
    interval = (posting.get("interval") or "").lower()
    unit = "k" if interval in ("yearly", "annual") else "/hr"
    if interval in ("yearly", "annual"):
        lo_str = f"${lo/1000:.0f}k" if lo else ""
        hi_str = f"${hi/1000:.0f}k" if hi else ""
    else:
        lo_str = f"${lo:.0f}{unit}" if lo else ""
        hi_str = f"${hi:.0f}{unit}" if hi else ""
    if lo_str and hi_str:
        return f"{lo_str}-{hi_str}"
    return lo_str or hi_str


def format_date_posted(posting: dict) -> str:
    """'2h ago' / '1d ago' / 'recent' if unknown."""
    dp = posting.get("date_posted")
    if not dp:
        return "recent"
    try:
        from datetime import datetime, date
        now = datetime.now()
        if isinstance(dp, date) and not isinstance(dp, datetime):
            dp = datetime.combine(dp, datetime.min.time())
        if not isinstance(dp, datetime):
            return str(dp)[:10]
        delta = now - dp
        if delta.days >= 1:
            return f"{delta.days}d ago"
        hours = delta.total_seconds() / 3600
        if hours >= 1:
            return f"{int(hours)}h ago"
        return "just now"
    except Exception:
        return str(dp)[:10]
