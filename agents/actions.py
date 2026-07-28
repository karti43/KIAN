from __future__ import annotations

import logging
import re
from urllib.parse import quote

from tools.osbridge import notify, open_app, open_url, open_url_in_chrome, open_url_in_safari

from .base import Agent, AgentResult

log = logging.getLogger("kian.agents.actions")

_URL_RE = re.compile(r"https?://[^\s\)\]\<\>\"']+", re.IGNORECASE)
_OPEN_VERBS = ("open", "launch", "navigate to", "go to", "visit")
_REFERENT_WORDS = ("them", "it", "those", "these", "all", "tab", "tabs", "link", "links", "url", "urls", "result", "results", "post", "posts", "page", "pages")

# Common sites → URL. So "open youtube" works, not just "open https://youtube.com".
# If the user adds a search-like phrase, we'll route to the search URL when known.
SITE_SHORTCUTS: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "youtube music": "https://music.youtube.com",
    "gmail": "https://mail.google.com",
    "google": "https://www.google.com",
    "google docs": "https://docs.google.com",
    "google drive": "https://drive.google.com",
    "google calendar": "https://calendar.google.com",
    "github": "https://github.com",
    "linkedin": "https://www.linkedin.com",
    "twitter": "https://twitter.com",
    "x": "https://x.com",
    "reddit": "https://www.reddit.com",
    "stackoverflow": "https://stackoverflow.com",
    "hacker news": "https://news.ycombinator.com",
    "hackernews": "https://news.ycombinator.com",
    "hn": "https://news.ycombinator.com",
    "instagram": "https://www.instagram.com",
    "indeed": "https://www.indeed.com",
    "glassdoor": "https://www.glassdoor.com",
    "wikipedia": "https://en.wikipedia.org",
    "chatgpt": "https://chat.openai.com",
    "claude": "https://claude.ai",
    "spotify": "https://open.spotify.com",
    "netflix": "https://www.netflix.com",
    "amazon": "https://www.amazon.com",
}

# Sites that support a URL-based search the agent can use when the user
# adds a phrase like "open youtube play jazz" → youtube.com/results?search_query=jazz
SITE_SEARCH_URLS: dict[str, str] = {
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "google": "https://www.google.com/search?q={q}",
    "duckduckgo": "https://duckduckgo.com/?q={q}",
    "github": "https://github.com/search?q={q}",
    "spotify": "https://open.spotify.com/search/{q}",
    "wikipedia": "https://en.wikipedia.org/wiki/Special:Search?search={q}",
    "amazon": "https://www.amazon.com/s?k={q}",
}


def _resolve_site_shortcut(text: str) -> list[str]:
    """Match 'open youtube' / 'open spotify play jazz' style requests.
    Returns 0+ URLs derived from the message.
    """
    t = text.lower().strip()
    # Strip the leading verb so we match the site name at the start
    for verb in _OPEN_VERBS:
        if t.startswith(verb + " "):
            t = t[len(verb) + 1:].strip()
            break
    # Strip "the" / "in chrome" / "in safari" / "in browser" tails
    t = re.sub(r"\s+in\s+(chrome|safari|firefox|browser)$", "", t).strip()
    t = re.sub(r"^the\s+", "", t).strip()

    # Sort site keys by length desc so "google docs" matches before "google"
    for key in sorted(SITE_SHORTCUTS, key=len, reverse=True):
        if t == key:
            return [SITE_SHORTCUTS[key]]
        if t.startswith(key + " "):
            tail = t[len(key) + 1:].strip()
            # Strip filler words: "and play", "and search", "play", "search for"
            tail = re.sub(r"^(and\s+)?(play|search(?:\s+for)?|find|look\s+up|watch|listen\s+to|browse)\s+",
                           "", tail).strip()
            if not tail:
                return [SITE_SHORTCUTS[key]]
            if key in SITE_SEARCH_URLS:
                return [SITE_SEARCH_URLS[key].format(q=quote(tail))]
            # Fall back to plain google search for the whole phrase
            return [SITE_SEARCH_URLS["google"].format(q=quote(f"{key} {tail}"))]
    return []
_QUESTION_STARTERS = ("why ", "what ", "how ", "when ", "who ", "where ", "which ",
                       "did you", "do you", "are you", "can you tell me",
                       "explain ", "tell me")


# Bare domains people type without a scheme: "dice.com", "dice.com/login",
# "boards.greenhouse.io/acme". Covers common career-portal TLDs too.
_BARE_DOMAIN_RE = re.compile(
    r"\b((?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+"
    r"(?:com|org|net|io|co|ai|dev|jobs|gov|edu|app|xyz|me|us|careers))"
    r"(/[^\s]*)?",
    re.IGNORECASE,
)


def _extract_urls(text: str) -> list[str]:
    text = text or ""
    cleaned: list[str] = []
    seen: set = set()

    def _add(u: str):
        u = u.rstrip(").,;:!?'\"")
        if u and u not in seen:
            seen.add(u)
            cleaned.append(u)

    for u in _URL_RE.findall(text):
        _add(u)
    # Bare domains → https:// (only if not already inside an http URL we found)
    for m in _BARE_DOMAIN_RE.finditer(text):
        full = m.group(0)
        if any(full in c for c in cleaned):
            continue
        _add("https://" + full)
    return cleaned


def _is_question(text: str) -> bool:
    """Defense-in-depth: even if the router misroutes a question to 'actions',
    we refuse it here. Questions belong in the chat route."""
    t = text.strip().lower()
    if t.endswith("?"):
        return True
    return any(t.startswith(q) for q in _QUESTION_STARTERS)


def _intent(text: str) -> str | None:
    t = text.lower()
    if any(t.startswith(v) or f" {v} " in f" {t} " for v in _OPEN_VERBS):
        if any(w in t for w in _REFERENT_WORDS) or _extract_urls(text):
            return "open_urls"
        if "chrome" in t or "browser" in t or "safari" in t:
            return "open_urls"
        # "open youtube" / "open spotify play jazz" — site shortcut
        if _resolve_site_shortcut(text):
            return "open_urls"
    return None


def _immediately_previous_assistant(recent: list[dict]) -> str | None:
    """Return content of the assistant message that came right before the
    current user turn. Do NOT walk past it into older history — that's how
    stale URLs from a different topic leak in."""
    # `recent` is chronological. The current user message is last.
    # Walk backwards; the first assistant we hit IS the immediately previous one.
    for msg in reversed(recent):
        if msg.get("role") == "assistant":
            return msg.get("content", "")
    return None


class ActionsAgent(Agent):
    name = "actions"

    def run(self, user_text: str, recent: list[dict], recalled: list[dict]) -> AgentResult:
        # Defense in depth: a question is never an action, even if the router said so.
        if _is_question(user_text):
            return AgentResult(
                direct_answer=(
                    "That looks like a question, not an action. "
                    "(Routed to actions by mistake — try rephrasing if you wanted me to do something.)"
                )
            )

        intent = _intent(user_text)
        if intent != "open_urls":
            return AgentResult(
                direct_answer=(
                    "I recognized this as an action request but couldn't tell what to do. "
                    "Try naming a site or URL — e.g. 'open dice.com', 'open my gmail', "
                    "or 'open the previous links in browser'."
                )
            )

        # URLs in user's own message take priority. Otherwise look ONLY at the
        # assistant message immediately preceding this turn — don't walk back
        # into older sessions or unrelated topics.
        urls = _extract_urls(user_text)
        # Site shortcut: "open youtube play jazz music" → youtube search
        if not urls:
            urls = _resolve_site_shortcut(user_text)
        if not urls:
            prev = _immediately_previous_assistant(recent)
            if prev is not None:
                urls = _extract_urls(prev)
        # Walk back through ALL recent assistant messages (not just the last),
        # so "open those links" works even if a chat turn came in between.
        if not urls:
            for msg in reversed(recent):
                if msg.get("role") == "assistant":
                    found = _extract_urls(msg.get("content", ""))
                    if found:
                        urls = found
                        break
        # Durable fallback: the job tracker remembers recently-fetched postings.
        if not urls:
            try:
                from tools.job_tracker import get_pending
                pending = get_pending(limit=10)
                urls = [p["url"] for p in pending if p.get("url")]
            except Exception:
                pass

        if not urls:
            return AgentResult(
                direct_answer=(
                    "No URLs found, boss. Run a job/research search first, then "
                    "'open those in chrome'. Or paste URLs directly."
                )
            )

        # Cap to keep us from accidentally opening 50 tabs
        urls = urls[:10]
        t = user_text.lower()
        use_chrome = "chrome" in t
        use_safari = "safari" in t
        opened: list[str] = []
        failed: list[str] = []
        for u in urls:
            if use_chrome:
                ok = open_url_in_chrome(u)
            elif use_safari:
                ok = open_url_in_safari(u)
            else:
                ok = open_url(u)
            (opened if ok else failed).append(u)

        target = "Chrome" if use_chrome else ("Safari" if use_safari else "default browser")
        lines = [f"Opened {len(opened)} URL(s) in {target}:"]
        for u in opened:
            lines.append(f"  ✓ {u}")
        if failed:
            lines.append("Failed:")
            for u in failed:
                lines.append(f"  ✗ {u}")
        return AgentResult(direct_answer="\n".join(lines))
