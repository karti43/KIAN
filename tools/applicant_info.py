from __future__ import annotations

"""Applicant info — one source of truth for every field auto-apply fills.

Reads from data/resume.json so the owner only updates it in one place.
"""

import logging
from typing import Optional

from tools.resume import load_resume

log = logging.getLogger("kian.tools.applicant_info")

# Fallback cover-letter blurb if resume.json doesn't have one
DEFAULT_COVER = (
    "I'm excited about this role and confident that my 3+ years of "
    "experience in data analysis and ML engineering — Python, SQL, "
    "TensorFlow, BERT — make me a strong fit. I'd love to contribute "
    "to your team."
)

# Password used ONLY for creating ATS accounts (Workday / iCIMS / etc.).
# Kept in env-var so it's not in git.
import os
ATS_PASSWORD = os.environ.get("KIAN_ATS_PASSWORD", "the owner@AutoJob1")


def build_info(resume: Optional[dict] = None) -> dict:
    """Build the INFO dict auto_apply uses. Flat string values.
    Pulls everything from resume.json — single source of truth."""
    if resume is None:
        try:
            resume = load_resume()
        except Exception as e:
            log.warning("load_resume failed: %s — using empty info", e)
            resume = {}

    full_name = resume.get("full_name") or " ".join(filter(None, [
        resume.get("first_name", ""), resume.get("last_name", "")
    ])).strip() or "the owner"

    parts = full_name.split()
    first = resume.get("first_name") or (parts[0] if parts else "the owner")
    last = resume.get("last_name") or (" ".join(parts[1:]) if len(parts) > 1 else "Doe")

    info = {
        "first_name":  first,
        "last_name":   last,
        "full_name":   full_name,
        "email":       resume.get("email", "you@example.com"),
        "phone":       resume.get("phone", "+1-555-123-4567").replace("-", "").replace("+", "").replace(" ", "")[-10:],
        "city":        resume.get("city", "Jersey City"),
        "state":       resume.get("state", "New Jersey"),
        "zipcode":     resume.get("zip", "07302"),
        "country":     resume.get("country", "United States"),
        "linkedin":    resume.get("linkedin", "").replace("https://", "").replace("http://", ""),
        "github":      resume.get("github", "").replace("https://", "").replace("http://", ""),
        "experience":  str(resume.get("years_experience", "3")),
        "salary":      str(resume.get("desired_salary", "110000")),
        "password":    ATS_PASSWORD,
        "street":      resume.get("address", "123 Main St"),
        "cover_letter": resume.get("cover_letter") or DEFAULT_COVER,
        "current_company": resume.get("current_company", "Self"),
        "current_title":   resume.get("current_title", "Data Analyst"),
        "authorized_to_work_us": resume.get("authorized_to_work_us", "Yes"),
        "requires_sponsorship":  resume.get("requires_sponsorship", "No"),
    }
    return info
