from __future__ import annotations

"""Wikipedia client — official APIs, no key, reliable.

Two endpoints used:
- action=query&list=search: full-text search
- REST /page/summary/{title}: lead extract for an article
"""

import re

import httpx

API = "https://en.wikipedia.org/w/api.php"
REST = "https://en.wikipedia.org/api/rest_v1"
UA = "KIAN/0.1 (local personal agent)"

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _strip(html: str) -> str:
    return _HTML_TAG_RE.sub("", html or "")


def search(query: str, limit: int = 3) -> list[dict]:
    """Return [{title, url, snippet}, ...]"""
    with httpx.Client(headers={"User-Agent": UA}, timeout=15.0) as client:
        r = client.get(
            API,
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "srlimit": limit,
                "format": "json",
            },
        )
        r.raise_for_status()
        hits = r.json().get("query", {}).get("search", [])
    out = []
    for h in hits:
        title = h["title"]
        out.append(
            {
                "title": title,
                "url": f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}",
                "snippet": _strip(h.get("snippet", "")),
            }
        )
    return out


def summary(title: str) -> dict:
    """Return {title, url, extract} for an article's lead section."""
    safe = title.replace(" ", "_")
    with httpx.Client(headers={"User-Agent": UA}, timeout=15.0, follow_redirects=True) as client:
        r = client.get(f"{REST}/page/summary/{safe}")
        r.raise_for_status()
        d = r.json()
    return {
        "title": d.get("title", title),
        "url": d.get("content_urls", {}).get("desktop", {}).get("page", ""),
        "extract": d.get("extract", ""),
    }
