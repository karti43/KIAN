"""LEGACY (unwired) — original JobSpy jobs agent, kept for reference only.
Superseded by agents/jobs.py which bridges to the kian-jobs pipeline.
"""
from __future__ import annotations

"""Job-search agent — JobSpy primary, DDG fallback.

Pipeline:
  1. JobSpy scrapes LinkedIn/Indeed/Glassdoor/ZipRecruiter for postings
     (with full JD text, salary, date_posted, company, location).
  2. Cheap embedding pre-filter ranks all postings vs the owner's resume.
  3. Deep LLM score (1-5 with reasoning) on top N candidates only — saves time.
  4. Filter to score ≥ threshold (default 4.0). Return ranked URLs.

Compound chain "and apply with my resume" hands these off to forms agent,
which now has the full JD for tailoring (much better than scraping the
posting page again).
"""

import logging
import os
import re
from typing import Optional

from tools.jobspy_search import coerce_to_jd_text, format_compensation, format_date_posted, search_jobs
from tools.url_safety import is_career_site
from tools.web import duckduckgo_search, fetch

from .base import Agent, AgentResult

log = logging.getLogger("kian.agents.jobs")

DEFAULT_SITES = ["linkedin", "indeed", "glassdoor", "zip_recruiter"]
DEFAULT_MIN_SCORE = float(os.environ.get("KIAN_MIN_SCORE", "3.5"))
DEFAULT_HOURS_OLD = int(os.environ.get("KIAN_HOURS_OLD", "24"))
PREFILTER_TOP_N = 10   # embedding pre-filter keeps top N
RETURN_TOP_N = 5        # final result count


def _extract_role_and_location(text: str, default_resume: Optional[dict] = None) -> tuple[str, Optional[str]]:
    """Parse role + location from natural-language input."""
    t = text.strip()
    # Strip trailing compound clauses before parsing
    t = re.sub(r"\s+and\s+(apply|open|fill|use|submit|review).*$", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(find|search( for)?|list|show me|give me|get me|research)\s+",
                "", t, flags=re.IGNORECASE)
    t = re.sub(r"^\d+\s+", "", t)
    loc_m = re.search(r"\bin\s+([A-Za-z][A-Za-z\s.]+(?:,\s*[A-Z]{2})?)\s*$", t)
    loc: Optional[str] = None
    if loc_m:
        loc = loc_m.group(1).strip(" ,.")
        t = t[: loc_m.start()].strip()
    t = re.sub(r"\s+(jobs?|postings?|openings?|roles?|positions?|vacancies)\b.*$",
                "", t, flags=re.IGNORECASE)
    role = t.strip(",. ") or "data analyst"
    if not loc and default_resume:
        if default_resume.get("city") and default_resume.get("state"):
            loc = f"{default_resume['city']}, {default_resume['state']}"
    return role, loc


def _embedder_singleton():
    """Cache the embedder so we don't reload per query."""
    cache = getattr(_embedder_singleton, "_cache", None)
    if cache is not None:
        return cache
    try:
        from sentence_transformers import SentenceTransformer
        emb = SentenceTransformer(
            "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
            device="cpu",
        )
        _embedder_singleton._cache = emb
        return emb
    except Exception as e:
        log.warning("embedder unavailable: %s", e)
        _embedder_singleton._cache = None
        return None


def _embed_prefilter(postings: list[dict], resume: dict, top_n: int) -> list[dict]:
    """Rank postings 0-1 by embedding similarity vs resume; return top_n."""
    embedder = _embedder_singleton()
    if not embedder or not postings:
        for p in postings:
            p["_emb"] = 0.0
        return postings[:top_n]
    try:
        import numpy as np
        resume_text = " | ".join(filter(None, [
            resume.get("current_title", ""),
            resume.get("summary", ""),
            str(resume.get("skills", "")),
        ]))
        resume_vec = embedder.encode([resume_text], normalize_embeddings=True)[0]
        jd_texts = [coerce_to_jd_text(p, max_chars=2500) for p in postings]
        jd_vecs = embedder.encode(jd_texts, normalize_embeddings=True,
                                    batch_size=8, show_progress_bar=False)
        for p, v in zip(postings, jd_vecs):
            p["_emb"] = float(np.dot(resume_vec, v))
    except Exception as e:
        log.warning("embed pre-filter failed: %s", e)
        for p in postings:
            p["_emb"] = 0.0
    postings.sort(key=lambda p: p["_emb"], reverse=True)
    return postings[:top_n]


def _deep_score(posting: dict, resume: dict, llm, model: str, embedder) -> dict:
    """LLM-rated 1-5 with reasoning + gaps. Returns the same posting with
    _score, _reasoning, _matched, _gaps populated."""
    from tools.jd_scorer import score_jd
    jd_text = coerce_to_jd_text(posting, max_chars=4000)
    s = score_jd(jd_text, resume, llm=llm, model=model, embedder=embedder)
    posting["_score"] = s["score"]
    posting["_reasoning"] = s["reasoning"]
    posting["_matched"] = s.get("matched", [])
    posting["_gaps"] = s.get("gaps", [])
    return posting


def _format_ranked(postings: list[dict], role: str, loc: Optional[str], hours_old: int,
                     total_scanned: int) -> str:
    """Build the user-facing display."""
    lines = [
        f"Found {len(postings)} strong matches out of {total_scanned} scanned for "
        f"**{role}**" + (f" in **{loc}**" if loc else "") + f" (past {hours_old}h):\n"
    ]
    for i, p in enumerate(postings, 1):
        score = p.get("_score", 0.0)
        comp = format_compensation(p)
        when = format_date_posted(p)
        bits = [f"[{score:.1f}/5]"]
        if p.get("title"):
            bits.append(p["title"])
        if p.get("company"):
            bits.append(f" — {p['company']}")
        if comp:
            bits.append(f" — {comp}")
        bits.append(f" — posted {when}")
        lines.append(f"{i}. " + " ".join(b for b in bits if b))
        if p.get("_reasoning"):
            lines.append(f"   {p['_reasoning'][:240]}")
        matched = p.get("_matched") or []
        gaps = p.get("_gaps") or []
        if matched:
            lines.append(f"   ✓ {', '.join(matched[:5])}")
        if gaps:
            lines.append(f"   ✗ missing: {', '.join(gaps[:3])}")
        lines.append(f"   {p['job_url']}")
        lines.append("")
    return "\n".join(lines).rstrip()


class LegacyJobSpyAgent(Agent):
    name = "jobs"

    def run(self, user_text: str, recent: list[dict], recalled: list[dict]) -> AgentResult:
        # 0. Pull resume (for default location + scoring)
        resume: dict = {}
        try:
            from tools.resume import load_resume
            resume = load_resume()
        except Exception:
            pass

        role, loc = _extract_role_and_location(user_text, default_resume=resume)
        hours_old = DEFAULT_HOURS_OLD
        # Allow "past 48 hours" / "past week" in the message
        m = re.search(r"past\s+(\d+)\s*(hours?|h|days?|d|weeks?|w)\b", user_text, re.IGNORECASE)
        if m:
            n, unit = int(m.group(1)), m.group(2).lower()
            if unit.startswith("d"):
                hours_old = n * 24
            elif unit.startswith("w"):
                hours_old = n * 24 * 7
            else:
                hours_old = n
        log.info("jobs: role=%r loc=%r hours_old=%d", role, loc, hours_old)

        # 1. JobSpy primary
        postings: list[dict] = []
        try:
            postings = search_jobs(role, location=loc, hours_old=hours_old,
                                     sites=DEFAULT_SITES, results_wanted=25)
            log.info("jobspy returned %d postings", len(postings))
        except Exception as e:
            log.warning("jobspy failed (%s); falling back to DDG", e)

        # 2. DDG fallback if JobSpy gave nothing
        if not postings:
            postings = self._ddg_fallback(role, loc)
            if not postings:
                return AgentResult(direct_answer=(
                    f"No postings found for '{role}'" + (f" in {loc}" if loc else "")
                    + f" in the past {hours_old}h. Try broadening (drop location), "
                    "longer window ('past 7 days'), or naming a specific site."
                ))

        # 3. Cheap embedding pre-filter — keep top N
        candidates = _embed_prefilter(postings, resume, top_n=PREFILTER_TOP_N)
        log.info("kept %d candidates after embed pre-filter", len(candidates))

        # 4. Deep LLM score on candidates
        embedder = _embedder_singleton()
        for p in candidates:
            try:
                _deep_score(p, resume,
                            llm=self.planner.llm if self.planner else None,
                            model=self.planner.model if self.planner else "",
                            embedder=embedder)
            except Exception as e:
                log.warning("deep score failed for %s: %s", p.get("title"), e)
                p["_score"] = 0.0

        # 5. Threshold + sort
        threshold = DEFAULT_MIN_SCORE
        qualified = [p for p in candidates if p.get("_score", 0.0) >= threshold]
        qualified.sort(key=lambda p: p.get("_score", 0.0), reverse=True)

        # ALWAYS write top 5 scored postings to tracker (qualified or not)
        # so 'apply with my resume' / 'apply to those' can pull them later.
        try:
            from tools.job_tracker import add_posting
            scored_sorted = sorted(candidates, key=lambda p: p.get("_score", 0.0), reverse=True)[:5]
            for p in scored_sorted:
                add_posting({
                    "title":        p.get("title", ""),
                    "company":      p.get("company", ""),
                    "url":          p.get("job_url", ""),
                    "match_score":  p.get("_score", 0),
                    "reasoning":    p.get("_reasoning", ""),
                    "site":         p.get("site", ""),
                    "location":     p.get("location", ""),
                    "salary":       format_compensation(p),
                    "date_posted":  p.get("date_posted"),
                })
        except Exception as e:
            log.warning("tracker write (top-N) failed: %s", e)

        if not qualified:
            top_below = sorted(candidates, key=lambda p: p.get("_score", 0.0), reverse=True)[:3]
            return AgentResult(direct_answer=(
                f"Scanned {len(postings)} postings for '{role}'"
                + (f" in {loc}" if loc else "")
                + f" but none scored ≥ {threshold}/5 against your resume.\n\n"
                "Top 3 below threshold (also written to tracker as PENDING):\n"
                + "\n".join(
                    f"  [{p.get('_score', 0.0):.1f}/5] {p.get('title')} — {p.get('company')}: "
                    f"{p.get('_reasoning', '')[:160]}"
                    for p in top_below
                )
                + f"\n\nNext steps:\n"
                f"  • 'apply with my resume' → applies to all 5 PENDING from tracker\n"
                f"  • `KIAN_MIN_SCORE=3.0 kian \"{user_text}\"` → broader auto-apply\n"
                f"  • 'open the first one in chrome' → manual review"
            ))

        final = qualified[:RETURN_TOP_N]
        body = _format_ranked(final, role, loc, hours_old, total_scanned=len(postings))
        urls = [p["job_url"] for p in final]

        # Write every qualified posting to the Excel tracker for the apply step
        try:
            from tools.job_tracker import add_posting
            for p in final:
                add_posting({
                    "title": p.get("title", ""),
                    "company": p.get("company", ""),
                    "url": p.get("job_url", ""),
                    "match_score": p.get("_score", 0),
                    "reasoning": p.get("_reasoning", ""),
                    "site": p.get("site", ""),
                    "location": p.get("location", ""),
                    "salary": format_compensation(p),
                    "date_posted": p.get("date_posted"),
                })
            body += "\n\n📋 Tracked in ~/Documents/jobs/kian_jobs_tracker.xlsx"
        except Exception as e:
            log.warning("tracker write failed: %s", e)

        # Pass the FULL postings dict to the forms agent via the orchestrator's
        # facts. We stash the most recent one in memory so apply-mode can use it.
        return AgentResult(
            tool_context=body,
            urls=urls,
            facts=[
                f"Found {len(qualified)} matching jobs for {role}"
                + (f" in {loc}" if loc else "")
                + f" (past {hours_old}h). Top: {final[0]['title']} @ {final[0]['company']} "
                  f"({final[0].get('_score', 0):.1f}/5)"
            ],
        )

    def _ddg_fallback(self, role: str, loc: Optional[str]) -> list[dict]:
        """Legacy DDG path — used only when JobSpy returns nothing.
        Yields posting-shaped dicts so downstream code is uniform."""
        log.info("ddg fallback for role=%r loc=%r", role, loc)
        sites = ["linkedin.com/jobs", "indeed.com", "greenhouse.io", "lever.co"]
        site_clause = " OR ".join(f"site:{s}" for s in sites)
        loc_clause = f' "{loc}"' if loc else ""
        query = f"({site_clause}) {role}{loc_clause}"
        try:
            results = duckduckgo_search(query, max_results=10)
        except Exception:
            return []
        out: list[dict] = []
        for r in results:
            if not is_career_site(r.get("url", "")):
                continue
            out.append({
                "site": (r.get("host") or "?").replace("www.", ""),
                "job_url": r["url"],
                "title": r.get("title", ""),
                "company": "",
                "location": loc or "",
                "description": "",  # DDG doesn't give us this
                "date_posted": None,
                "min_amount": None, "max_amount": None,
            })
        return out
