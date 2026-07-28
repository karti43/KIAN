from __future__ import annotations

"""Resume tailoring — EXACTLY 2 Ollama calls. No verification loops.

Call 1: extract_keywords(jd)   → the exact technical terms/skills an ATS scans for
Call 2: rewrite(resume, kws)   → weave EVERY keyword into real sentences, ATS-clean

Goal: a resume that (a) passes ATS keyword filters (Jobalytics-style), and
(b) a human scanning 250 resumes picks yours in 6 seconds. No 4x hangs.
"""

import json
import logging
import re
from typing import Optional

log = logging.getLogger("kian.tools.resume_tailor")


# ── Call 1: keyword extraction ──────────────────────────────────────────────

_KW_PROMPT = """You are an ATS keyword extractor. From the JOB DESCRIPTION below,
extract the EXACT technical terms, tools, skills, and qualifications an Applicant
Tracking System scans for. Include: programming languages, frameworks, libraries,
databases, cloud/tools, methodologies, and 2-4 word skill phrases.

Rules:
- Use the EXACT casing/spelling from the JD (e.g. "PostgreSQL" not "postgres").
- Order by importance (most-required first).
- 15-25 keywords max. No fluff words like "team player".

Return STRICT JSON: {"keywords": ["kw1","kw2",...], "must_have": ["top 5 hard requirements"]}

JOB DESCRIPTION:
{jd}"""


def extract_keywords(jd: str, llm, model: str) -> dict:
    """One Ollama call. Returns {keywords:[...], must_have:[...]}."""
    try:
        raw = llm.chat(
            model,
            [{"role": "user", "content": _KW_PROMPT.replace("{jd}", jd[:4000])}],
            temperature=0.0, num_ctx=6144, format_json=True,
        )
    except Exception as e:
        log.warning("keyword call failed: %s", e)
        return {"keywords": [], "must_have": []}
    data = _loose_json(raw) or {}
    kws = [k.strip() for k in data.get("keywords", []) if k and k.strip()][:25]
    must = [k.strip() for k in data.get("must_have", []) if k and k.strip()][:5]
    return {"keywords": kws, "must_have": must}


# ── Call 2: rewrite with keywords woven in ──────────────────────────────────

_REWRITE_PROMPT = """You are an expert resume writer optimizing for BOTH an ATS
and a human recruiter scanning 250 resumes in one sitting.

CANDIDATE (facts you must NOT invent beyond these):
{resume}

KEYWORDS TO INCLUDE (weave naturally into real sentences — this is the #1 goal):
{keywords}

TOP HARD REQUIREMENTS (make sure these appear early + prominently):
{must_have}

Write a tailored resume. STRICT RULES:
- Include EVERY keyword above at least once, inside a real accomplishment sentence
  (never a keyword-stuffed list of comma junk). If a keyword genuinely doesn't fit
  the candidate's background, put it in the SKILLS line.
- Lead each experience bullet with a strong verb + quantified impact.
- Keep it truthful to the candidate's actual experience.
- Plain text, ATS-safe: no tables, no columns, no graphics, standard section
  headers (SUMMARY, SKILLS, EXPERIENCE, EDUCATION).
- The SUMMARY (2-3 lines) must front-load the top 5 hard requirements so a
  recruiter picks it in 6 seconds.

Return STRICT JSON:
{"summary": "...", "skills": "comma-separated, keyword-rich", "cover_letter": "3-4 sentence, keyword-aware"}"""


def rewrite(resume: dict, keywords: list[str], must_have: list[str],
            llm, model: str) -> dict:
    """Second (final) Ollama call. Returns {summary, skills, cover_letter}."""
    compact = "\n".join(filter(None, [
        f"Name: {resume.get('full_name','')}",
        f"Current title: {resume.get('current_title','')}",
        f"Years: {resume.get('years_experience','')}",
        f"Existing skills: {resume.get('skills','')}",
        f"Base summary: {resume.get('summary','')}",
    ]))
    prompt = (_REWRITE_PROMPT
              .replace("{resume}", compact[:2500])
              .replace("{keywords}", ", ".join(keywords) or "(none)")
              .replace("{must_have}", ", ".join(must_have) or "(none)"))
    try:
        raw = llm.chat(
            model,
            [{"role": "user", "content": prompt}],
            temperature=0.25, num_ctx=8192, format_json=True,
        )
    except Exception as e:
        log.warning("rewrite call failed: %s", e)
        return {}
    return _loose_json(raw) or {}


# ── Orchestrator: the whole thing in 2 calls ────────────────────────────────

def tailor(jd: str, resume: dict, llm, model: str,
           job_title: Optional[str] = None, company: Optional[str] = None) -> dict:
    """2 Ollama calls total. Returns a resume dict with tailored
    summary/skills/cover_letter + the keyword set (for ATS reporting)."""
    if not jd or not jd.strip():
        return dict(resume)

    kw = extract_keywords(jd, llm, model)               # call 1
    rw = rewrite(resume, kw["keywords"], kw["must_have"], llm, model)  # call 2

    out = dict(resume)
    if rw.get("summary"):
        out["summary"] = rw["summary"].strip()
    if rw.get("skills"):
        out["skills"] = rw["skills"].strip()
    if rw.get("cover_letter"):
        out["cover_letter"] = rw["cover_letter"].strip()
    # Attach for ATS coverage reporting
    out["_keywords"] = kw["keywords"]
    out["_must_have"] = kw["must_have"]
    out["_kw_coverage"] = _coverage(out, kw["keywords"])
    return out


def _coverage(resume: dict, keywords: list[str]) -> float:
    """% of keywords that appear in the tailored resume text."""
    if not keywords:
        return 100.0
    blob = " ".join(str(resume.get(k, "")) for k in
                     ("summary", "skills", "cover_letter")).lower()
    hit = sum(1 for k in keywords if k.lower() in blob)
    return round(100.0 * hit / len(keywords), 1)


def _loose_json(text: str) -> Optional[dict]:
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text or "", re.DOTALL)
        if not m:
            return None
        try:
            return json.loads(m.group(0))
        except Exception:
            return None
