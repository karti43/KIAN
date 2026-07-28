from __future__ import annotations

"""URL safety filter.

Blocks:
- .onion (Tor)
- known adult / piracy / leak / dark patterns in the URL string
- non http/https schemes

Allowlists (explicitly OK regardless):
- Well-known career sites — used by the jobs agent
- Wikipedia, common reference sites
"""

import re
from urllib.parse import urlparse

# Tlds and hostnames we never touch
BLOCKED_TLDS = (".onion",)
BLOCKED_DOMAINS = {
    # placeholder list — easy to extend
}

# Substrings that, if found in the URL, mark it as off-limits
BLOCKED_URL_PATTERNS = (
    "warez", "torrent", "piratebay", "thepiratebay",
    "leak", "leaked", "leakedmodels",
    "porn", "xxx", "nsfw", "onlyfans",
    "darkweb", "dark-web", "hidden-services",
    "carding", "crackz", "hackthissite",
)

# Career sites we explicitly trust (helps the jobs agent)
ALLOWLISTED_CAREER_DOMAINS = {
    "linkedin.com", "indeed.com", "glassdoor.com", "monster.com",
    "ziprecruiter.com", "wellfound.com", "angel.co", "angellist.com",
    "greenhouse.io", "lever.co", "ashbyhq.com", "workday.com",
    "smartrecruiters.com", "jobvite.com", "icims.com",
    "myworkdayjobs.com", "successfactors.com", "taleo.net",
    "builtin.com", "stackoverflow.com", "weworkremotely.com",
    "google.com/careers", "facebook.com/careers", "amazon.jobs", "apple.com/careers", "microsoft.com/careers", "netflix.com/jobs", "salesforce.com/company/careers", "adobe.com/careers", "ibm.com/careers", 
"oracle.com/corporate/careers", "airbnb.com/careers", "uber.com/careers", "lyft.com/careers", "twitter.com/careers", "snap.com/en-US/jobs", "stripe.com/jobs", "squareup.com/us/en/careers", "palantir.com/careers", "snowflake.com/careers", "instagram.com", "github.com/about/careers", "gitlab.com/jobs", "digitalocean.com/careers", "cloudflare.com/careers", "atlassian.com/company/careers", "slack.com/careers",
 "zoom.us/careers", "dropbox.com/jobs", "asana.com/jobs", "notion.com/careers", "anthropic.com/careers", "stability.ai/careers", "openai.com/careers", "deepmind.com/careers", "cohere.ai/careers", "mistral.ai/careers", "together.xyz/careers", "huggingface.co/careers", "runwayml.com/careers", "midjourney.com/jobs", "stability.ai/careers", "replicate.com/jobs",
}


def _host(url: str) -> str:
    try:
        return urlparse(url).netloc.lower()
    except Exception:
        return ""


def is_safe(url: str) -> bool:
    """True iff KIAN should be willing to fetch / open this URL."""
    if not url:
        return False
    try:
        p = urlparse(url)
    except Exception:
        return False
    if p.scheme not in ("http", "https"):
        return False
    host = p.netloc.lower()
    if not host:
        return False
    for tld in BLOCKED_TLDS:
        if host.endswith(tld):
            return False
    for d in BLOCKED_DOMAINS:
        if host == d or host.endswith("." + d):
            return False
    low = url.lower()
    for pat in BLOCKED_URL_PATTERNS:
        if pat in low:
            return False
    return True


def is_career_site(url: str) -> bool:
    """True if URL is on the allowlisted career sites."""
    host = _host(url)
    if not host:
        return False
    for d in ALLOWLISTED_CAREER_DOMAINS:
        if host == d or host.endswith("." + d):
            return True
    return False


def filter_urls(urls: list[str]) -> list[str]:
    return [u for u in urls if is_safe(u)]
