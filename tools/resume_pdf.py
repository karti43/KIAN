from __future__ import annotations

"""Convert a PDF resume into the JSON schema KIAN's forms agent uses.

Strategy:
1. Extract text with pdfplumber.
2. Regex out the predictable fields (email, phone, LinkedIn, GitHub, city/state).
3. Heuristically grab the candidate's name from the first line.
4. Pull the SKILLS section.
5. Save to data/resume.json (or wherever the user wants).

The user can edit the JSON afterward — this is meant to be a 90% solution.
"""

import json
import logging
import re
from pathlib import Path
from typing import Any

log = logging.getLogger("kian.tools.resume_pdf")

EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
PHONE_RE = re.compile(r"\+?1?\s*\(?(\d{3})\)?[\s\-.]+(\d{3})[\s\-.]+(\d{4})")
LINKEDIN_RE = re.compile(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[\w\-]+/?", re.IGNORECASE)
GITHUB_RE = re.compile(r"(?:https?://)?(?:www\.)?github\.com/[\w\-]+/?", re.IGNORECASE)
# "Jersey City, NJ" — city, state-code (US-style)
LOCATION_RE = re.compile(r"([A-Z][a-zA-Z\s.]+),\s*([A-Z]{2})\b")


def extract_text(pdf_path: Path) -> str:
    """Read the PDF and return all text concatenated."""
    try:
        import pdfplumber  # type: ignore
    except ImportError as e:
        raise RuntimeError(
            "pdfplumber not installed. Run: pip install pdfplumber"
        ) from e
    pages: list[str] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            txt = page.extract_text() or ""
            pages.append(txt)
    return "\n".join(pages)


def parse_resume_text(text: str) -> dict[str, Any]:
    """Extract structured fields from raw resume text."""
    out: dict[str, Any] = {}

    # Name: first non-blank line that's mostly uppercase or title case
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        # Heuristic: name lines are short and don't contain @ or digits or pipes
        if (
            2 <= len(line.split()) <= 5
            and "@" not in line
            and not any(ch.isdigit() for ch in line)
            and "|" not in line
        ):
            out["full_name"] = " ".join(w.capitalize() for w in line.split())
            parts = out["full_name"].split()
            out["first_name"] = parts[0]
            out["last_name"] = " ".join(parts[1:]) if len(parts) > 1 else ""
            break

    # Email
    m = EMAIL_RE.search(text)
    if m:
        out["email"] = m.group(0)

    # Phone (normalize)
    m = PHONE_RE.search(text)
    if m:
        out["phone"] = f"+1-{m.group(1)}-{m.group(2)}-{m.group(3)}"

    # LinkedIn
    m = LINKEDIN_RE.search(text)
    if m:
        url = m.group(0)
        if not url.startswith("http"):
            url = "https://" + url
        out["linkedin"] = url

    # GitHub
    m = GITHUB_RE.search(text)
    if m:
        url = m.group(0)
        if not url.startswith("http"):
            url = "https://" + url
        out["github"] = url

    # Location
    m = LOCATION_RE.search(text)
    if m:
        city, state = m.group(1).strip(), m.group(2).strip()
        # Filter false positives (must look like a real US city — short city name)
        if len(city) <= 30 and len(state) == 2:
            out["city"] = city
            out["state"] = state
            out["country"] = "USA"

    # Skills section: take everything after "SKILLS" or "TECHNICAL SKILLS" heading
    skills_match = re.search(
        r"(?:SKILLS|TECHNICAL SKILLS|TECH STACK)\s*[:\n](.+?)(?:\n[A-Z][A-Z\s]{4,}\n|\Z)",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if skills_match:
        skills_text = skills_match.group(1)
        # Extract distinct tokens — split on comma, semicolon, slash, pipe
        tokens = re.split(r"[,;|/\n]", skills_text)
        skills: list[str] = []
        seen: set = set()
        # Single-letter languages we DO want to keep (R, C, …)
        SINGLE_LETTER_OK = {"r", "c"}
        for t in tokens:
            t = t.strip().rstrip(".")
            # Filter out section labels like "Programming Languages & Tools:"
            t = re.sub(r"^.+?:\s*", "", t)
            t = t.strip()
            tl = t.lower()
            if not t or tl in seen or t.isspace() or not any(ch.isalpha() for ch in t):
                continue
            if len(t) > 30:
                continue
            if len(t) < 2 and tl not in SINGLE_LETTER_OK:
                continue
            seen.add(tl)
            skills.append(t)
        if skills:
            out["skills"] = skills[:30]  # cap

    # Summary: first 3 lines after EDUCATION / PROFESSIONAL SUMMARY if present,
    # else a synthesized line.
    summary_match = re.search(
        r"(?:SUMMARY|PROFESSIONAL SUMMARY|ABOUT)\s*[:\n](.+?)(?:\n[A-Z][A-Z\s]{4,}\n|\Z)",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if summary_match:
        out["summary"] = summary_match.group(1).strip().replace("\n", " ")[:400]
    elif out.get("first_name"):
        out["summary"] = (
            f"{out['first_name']} {out.get('last_name', '')} — see attached resume for full details."
        )

    # Fields we don't have from PDF but the user may want — leave as known-good defaults
    out.setdefault("authorized_to_work_us", "Yes")
    out.setdefault("requires_sponsorship", "Unknown")
    out.setdefault("cover_letter", "")
    out.setdefault("portfolio", out.get("github") or "")
    out.setdefault("website", out.get("linkedin") or "")

    return out


def _llm_summary(text: str, llm=None, model: str = "qwen2.5:3b-instruct") -> str | None:
    """Use the small planner to write a 1-2 sentence summary from the resume text.

    Best-effort — returns None on any failure (so import still works without LLM).
    """
    if llm is None:
        try:
            from orchestrator.llm import OllamaClient
            llm = OllamaClient("http://127.0.0.1:11434", timeout=60)
            if not llm.ping():
                return None
        except Exception:
            return None
    prompt = (
        "Below is the text of a resume. Write a single concise sentence "
        "(under 220 chars) summarizing the candidate's background — their role, "
        "specialties, and key tools/skills. NO greetings, NO 'I am'. Just the "
        "third-person summary line.\n\n"
        f"Resume:\n{text[:3500]}\n\nSummary:"
    )
    try:
        out = llm.generate(model, prompt, temperature=0.2, num_ctx=4096)
        out = out.strip().split("\n")[0].strip().strip('"')
        if 30 <= len(out) <= 400:
            return out
    except Exception as e:
        log.warning("LLM summary failed: %s", e)
    return None


def import_pdf_to_json(
    pdf_path: Path,
    output_path: Path = Path.home() / "KIAN" / "data" / "resume.json",
    use_llm_summary: bool = True,
) -> dict[str, Any]:
    """End-to-end: PDF → parsed dict → written to JSON."""
    text = extract_text(pdf_path)
    parsed = parse_resume_text(text)
    if use_llm_summary:
        summary = _llm_summary(text)
        if summary:
            parsed["summary"] = summary
    parsed["_source_pdf"] = str(pdf_path)
    parsed["_pdf_text_chars"] = len(text)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(parsed, indent=2))
    log.info("wrote %s (%d fields)", output_path, len(parsed))
    return parsed
