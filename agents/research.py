from __future__ import annotations

import logging
import re
from difflib import get_close_matches

from tools import wikipedia as wiki
from tools.web import duckduckgo_search, fetch_and_extract

from .base import Agent, AgentResult

log = logging.getLogger("kian.agents.research")

# Words too short or too common to flag for spell-correction.
_STOPWORDS = {
    "the", "and", "for", "with", "from", "about", "what", "does", "say",
    "this", "that", "deep", "research", "find", "search", "tell", "give",
    "info", "information", "data", "tell", "show", "list",
}

# Filler phrases stripped before searching so the query is keyword-rich.
_FILLER_RE = re.compile(
    r"^(what(?:'s| is| does| do)?\s+(?:wikipedia\s+say\s+about\s+|the\s+)?|"
    r"tell me about\s+|find\s+|search\s+(?:for\s+)?|look up\s+|"
    r"can you\s+(?:please\s+)?(?:find|search|tell me about)\s+)",
    re.IGNORECASE,
)


def _clean_query(text: str) -> str:
    q = text.strip().rstrip("?.! ")
    q = _FILLER_RE.sub("", q).strip()
    return q or text.strip()


_TELUGU_SCRIPT_RE = re.compile(r"[ఀ-౿]")


def _refine_query_llm(text: str, planner) -> str:
    """Use the small planner to distill a noisy/multilingual message into a
    clean English search query. Triggered only for long or multilingual input
    so we don't pay the latency on simple queries."""
    prompt = (
        "Extract the core web search query from the user's request below. "
        "Reply with ONLY the query, no quotes, no explanation. "
        "Keep it to 4-10 keywords. Translate any non-English words to English. "
        "If the user mentions a city, role, topic — keep those.\n\n"
        f"User request: {text.strip()}\n\nSearch query:"
    )
    try:
        q = planner.llm.generate(
            planner.model, prompt, temperature=0.0, num_ctx=1024
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("query refinement failed: %s", exc)
        return _clean_query(text)
    # Take first line, strip quotes/punctuation that the model often adds
    q = q.strip().split("\n")[0].strip().strip('"').strip("'").rstrip(".,?!;:")
    if 2 <= len(q) <= 120:
        log.info("refined query: %r → %r", text[:60], q)
        return q
    return _clean_query(text)


def _maybe_refine(text: str, planner) -> str:
    """Decide whether to spend an extra LLM call to distill the query."""
    cleaned = _clean_query(text)
    word_count = len(cleaned.split())
    has_telugu_script = bool(_TELUGU_SCRIPT_RE.search(text))
    looks_noisy = word_count > 8 or has_telugu_script or ("," in cleaned and word_count > 5)
    if not looks_noisy:
        return cleaned
    return _refine_query_llm(text, planner)


def _from_wikipedia(query: str, max_articles: int = 2) -> list[dict]:
    """Search Wikipedia + pull lead summaries. Returns [{title, url, text}, ...]"""
    hits = wiki.search(query, limit=max_articles)
    log.info("wikipedia got %d hits", len(hits))
    out: list[dict] = []
    for h in hits[:max_articles]:
        try:
            s = wiki.summary(h["title"])
            text = s["extract"] or h["snippet"]
            if not text:
                continue
            out.append({"title": s["title"], "url": s["url"] or h["url"], "text": text[:1800]})
        except Exception as e:
            log.warning("wiki summary failed for %s: %s", h["title"], e)
    return out


def _from_ddg(query: str, max_results: int = 3) -> list[dict]:
    """DDG search + fetch top results. Returns [{title, url, text}, ...]"""
    results = duckduckgo_search(query, max_results=max_results + 1)
    log.info("ddg got %d hits", len(results))
    out: list[dict] = []
    for r in results[:max_results]:
        try:
            page = fetch_and_extract(r["url"], max_chars=1500)
            log.info("fetched %s (%d chars)", r["url"], len(page["text"]))
            out.append({"title": r["title"], "url": r["url"], "text": page["text"]})
        except Exception as e:
            log.warning("fetch failed for %s: %s", r["url"], e)
    return out


def _detect_spelling_corrections(query: str, sources: list[dict]) -> dict:
    """Compare query tokens to source title tokens. If a query token is missing
    from all titles but a close match IS present, flag the likely correction.

    Example: query 'krikland water' + titles mentioning 'kirkland' →
    {'krikland': 'kirkland'}"""
    query_tokens = [
        t for t in re.findall(r"[a-zA-Z]+", query.lower())
        if len(t) >= 4 and t not in _STOPWORDS
    ]
    title_text = " ".join(s.get("title", "") for s in sources).lower()
    title_tokens = set(re.findall(r"[a-zA-Z]+", title_text))
    corrections: dict = {}
    for qt in query_tokens:
        if qt in title_tokens:
            continue
        close = get_close_matches(qt, list(title_tokens), n=1, cutoff=0.75)
        if close and close[0] != qt:
            corrections[qt] = close[0]
    return corrections


class ResearchAgent(Agent):
    name = "research"

    def run(self, user_text: str, recent: list[dict], recalled: list[dict]) -> AgentResult:
        # For messy/multilingual prompts, distill via small planner first;
        # otherwise just strip filler. Keeps simple queries fast.
        query = _maybe_refine(user_text, self.planner)
        log.info("research query: %r (from %r)", query, user_text[:80])
        prefers_wiki = "wikipedia" in user_text.lower()

        sources: list[dict] = []
        used: list[str] = []

        # Try the preferred source first, then the other as fallback.
        order = (["wikipedia", "ddg"] if prefers_wiki else ["ddg", "wikipedia"])
        for src in order:
            if sources:
                break
            try:
                if src == "wikipedia":
                    sources = _from_wikipedia(query, max_articles=2)
                else:
                    sources = _from_ddg(query, max_results=3)
                if sources:
                    used.append(src)
            except Exception as e:
                log.warning("source %s failed: %s", src, e)

        if not sources:
            return AgentResult(
                direct_answer=(
                    f"I couldn't find anything for '{query}'. A few possibilities:\n"
                    "  • the spelling might be off — try rewording\n"
                    "  • the query might be too narrow — give me more context\n"
                    "  • search may be temporarily blocked\n\n"
                    "What did you have in mind?"
                )
            )

        # Spell-check style: if query terms don't appear in any source title but
        # close matches do, surface that as a clarification instead of pushing
        # a weak answer through the planner.
        corrections = _detect_spelling_corrections(query, sources)
        if corrections:
            sug_lines = [f"  • '{old}' → '{new}'" for old, new in corrections.items()]
            corrected = query
            for old, new in corrections.items():
                corrected = re.sub(
                    r"\b" + re.escape(old) + r"\b", new, corrected, flags=re.IGNORECASE
                )
            return AgentResult(
                direct_answer=(
                    f"I searched for '{query}' but the results suggest possible typos:\n"
                    + "\n".join(sug_lines)
                    + f"\n\nDid you mean: **{corrected}**? Reply with the correct query "
                    "and I'll re-search."
                )
            )

        src_lines = [f"- {s['title']} — {s['url']}" for s in sources]
        content_blocks = [
            f"### {s['title']}\nURL: {s['url']}\n\n{s['text']}" for s in sources
        ]
        ctx = (
            f"Search query: {query}\n"
            f"Source used: {', '.join(used)}\n\n"
            f"Sources:\n" + "\n".join(src_lines) + "\n\n"
            f"Content:\n\n" + "\n\n---\n\n".join(content_blocks)
        )
        source_urls = [s["url"] for s in sources if s.get("url")]
        return AgentResult(tool_context=ctx, urls=source_urls)
