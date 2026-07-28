from __future__ import annotations

"""Score a job description against the owner's resume.

Two-part score:
  1. Embedding cosine similarity → 0.0-1.0 numeric proximity
  2. Planner LLM rates 1-5 with one-line reasoning ("4.5/5 — strong Python/SQL match, missing dbt")

Final score = blend of both, returned with reasoning. Used by the jobs agent
to filter out low-match postings before applying.
"""

import json
import logging
import re
from typing import Optional

log = logging.getLogger("kian.tools.jd_scorer")


def _embed_similarity(jd: str, resume_dict: dict, embedder) -> float:
    """0.0-1.0 cosine similarity of embeddings."""
    if embedder is None:
        return 0.0
    resume_text = " | ".join(filter(None, [
        resume_dict.get("summary", ""),
        str(resume_dict.get("skills", "")),
        resume_dict.get("current_title", ""),
    ]))
    if not resume_text or not jd:
        return 0.0
    import numpy as np
    try:
        vecs = embedder.encode([jd, resume_text], normalize_embeddings=True)
        sim = float(np.dot(vecs[0], vecs[1]))
        return max(0.0, min(1.0, sim))
    except Exception as e:
        log.warning("embedder failed: %s", e)
        return 0.0


_RATER_SYSTEM = (
    "You are rating how well a candidate's resume matches a SPECIFIC job description. "
    "Output STRICT JSON only:\n"
    '{"score": <1.0-5.0, half-points OK>, "reasoning": "<2 specific sentences citing'
    ' actual skills from BOTH the resume AND the JD>", '
    '"matched": ["skill1", "skill2"], "gaps": ["missing1", "missing2"]}\n\n'
    "Scoring rubric — be PRECISE and DIFFERENTIATE jobs:\n"
    " 5.0  Perfect fit: 80%+ of their listed skills are required by THIS JD, "
    "their seniority matches, plus bonus skills the JD asks for.\n"
    " 4.5  Strong: 70%+ skill match, right seniority. Worth applying.\n"
    " 4.0  Good fit: 60%+ skill match. Apply if interested.\n"
    " 3.5  Decent stretch: 50% match, missing 1-2 important skills but core overlaps.\n"
    " 3.0  Weak fit: only foundational skills overlap; significant gaps.\n"
    " 2.0  Mismatch: wrong domain or seniority.\n"
    " 1.0  Totally wrong field.\n\n"
    "RULES:\n"
    "- Different jobs MUST get different scores unless truly identical. "
    "If you give two jobs the same score, you're not paying attention.\n"
    "- 'reasoning' must name AT LEAST 3 concrete skills/tools from the JD by name. "
    "Vague phrases like 'skills align well' are FORBIDDEN.\n"
    "- Be honest. the owner gets a lot of mediocre data-analyst postings — call them out "
    "as 3.5/4.0 if they actually fit, not 3.0 across the board out of caution."
)


def _llm_rate(jd: str, resume_dict: dict, llm, model: str) -> Optional[dict]:
    """Ask the planner LLM for a 1-5 rating. None on failure."""
    if llm is None or not model:
        return None
    user_block = (
        f"Candidate (the owner):\n"
        f"  Title: {resume_dict.get('current_title', 'Data Analyst')}\n"
        f"  Skills: {resume_dict.get('skills', '')}\n"
        f"  Summary: {resume_dict.get('summary', '')}\n\n"
        f"Job description (first 2500 chars):\n{jd[:2500]}\n\n"
        "Rate the match."
    )
    try:
        raw = llm.chat(
            model,
            [
                {"role": "system", "content": _RATER_SYSTEM},
                {"role": "user", "content": user_block},
            ],
            temperature=0.0, num_ctx=8192, format_json=True,
        )
    except Exception as e:
        log.warning("rater LLM call failed: %s", e)
        return None
    try:
        return json.loads(raw)
    except Exception:
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if not m:
            return None
        try:
            return json.loads(m.group(0))
        except Exception:
            return None


def score_jd(jd: str, resume_dict: dict, llm=None, model: str = "",
              embedder=None) -> dict:
    """Combined score. Returns:
    {
      'score': 4.5,            # 1.0-5.0
      'reasoning': '...',      # one-line LLM rationale
      'embed_sim': 0.78,       # raw embedding cosine
      'matched': [...],        # LLM-extracted matched skills
      'gaps': [...],           # LLM-extracted gaps
    }
    """
    out = {
        "score": 0.0, "reasoning": "(no scoring done)", "embed_sim": 0.0,
        "matched": [], "gaps": [],
    }
    if not jd or not jd.strip():
        out["reasoning"] = "empty job description"
        return out

    out["embed_sim"] = _embed_similarity(jd, resume_dict, embedder)

    rated = _llm_rate(jd, resume_dict, llm, model)
    if rated:
        # Trust the LLM score as primary; sanity-cap with embedding sim if wildly off
        llm_score = float(rated.get("score", 3.0))
        llm_score = max(1.0, min(5.0, llm_score))
        # If embedding strongly disagrees (LLM says 5, embed says 0.2), pull down
        emb = out["embed_sim"]
        if llm_score >= 4.0 and emb < 0.25:
            llm_score = min(llm_score, 3.0)
            rated["reasoning"] = (rated.get("reasoning", "") +
                                    " [adjusted down: embedding similarity low]").strip()
        out["score"] = round(llm_score, 1)
        out["reasoning"] = rated.get("reasoning", "")[:300]
        out["matched"] = rated.get("matched", [])[:10]
        out["gaps"] = rated.get("gaps", [])[:10]
    else:
        # No LLM → fall back to embedding-only score, mapped to 1-5
        out["score"] = round(1.0 + out["embed_sim"] * 4.0, 1)
        out["reasoning"] = "embedding-only score (LLM unavailable)"

    return out
