from __future__ import annotations

import re
from typing import Optional
from urllib.parse import quote_plus, urlparse

import httpx
from bs4 import BeautifulSoup

from tools.url_safety import is_safe as _url_is_safe

UA = "Mozilla/5.0 (Macintosh; KIAN/0.1) AppleWebKit/537.36 (KHTML, like Gecko) Safari/537.36"


def fetch(url: str, timeout: float = 15.0, max_bytes: int = 1_500_000) -> dict:
    if not _url_is_safe(url):
        raise ValueError(f"refusing unsafe URL: {url!r}")
    headers = {"User-Agent": UA, "Accept-Language": "en;q=0.9"}
    with httpx.Client(follow_redirects=True, timeout=timeout, headers=headers) as client:
        r = client.get(url)
        r.raise_for_status()
        content = r.content[:max_bytes]
    return {"url": str(r.url), "status": r.status_code, "html": content.decode("utf-8", errors="replace")}


def extract_text(html: str, max_chars: int = 8000) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "header", "footer", "nav", "aside", "form"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    text = re.sub(r"\n{2,}", "\n\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()[:max_chars]


def fetch_and_extract(url: str, max_chars: int = 8000) -> dict:
    page = fetch(url)
    return {"url": page["url"], "text": extract_text(page["html"], max_chars=max_chars)}


def duckduckgo_search(query: str, max_results: int = 5) -> list[dict]:
    """Search DuckDuckGo via the maintained `ddgs` library (no API key).

    Falls back to a tiny HTML scrape if `ddgs` is unavailable so the agent
    still degrades gracefully.
    """
    try:
        from ddgs import DDGS  # type: ignore
    except ImportError:
        return _ddg_html_scrape_fallback(query, max_results)

    out: list[dict] = []
    try:
        with DDGS() as ddgs:
            for r in ddgs.text(query, max_results=max_results * 2):  # over-fetch, we filter
                href = r.get("href") or r.get("url") or ""
                title = r.get("title") or ""
                if not href or not title or not _url_is_safe(href):
                    continue
                out.append({"title": title, "url": href, "host": urlparse(href).netloc})
                if len(out) >= max_results:
                    break
    except Exception:
        return _ddg_html_scrape_fallback(query, max_results)
    return out


def _ddg_html_scrape_fallback(query: str, max_results: int) -> list[dict]:
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    try:
        page = fetch(url, timeout=15.0)
    except Exception:
        return []
    soup = BeautifulSoup(page["html"], "html.parser")
    results: list[dict] = []
    selectors = ["a.result__a", "h2 a", "a.result-link", ".result__title a"]
    seen: set = set()
    for sel in selectors:
        for a in soup.select(sel):
            href = a.get("href", "")
            title = a.get_text(strip=True)
            if not href or not title or href in seen:
                continue
            if not (href.startswith("http://") or href.startswith("https://")):
                continue
            seen.add(href)
            results.append({"title": title, "url": href, "host": urlparse(href).netloc})
            if len(results) >= max_results:
                return results
    return results
