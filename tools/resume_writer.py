from __future__ import annotations

"""Generate a tailored .docx resume from resume.json + JD-specific overrides.

File path convention:
  ~/Documents/resume/the owner_<Company>_<Title>_resume.docx

Falls back to a sensible default name if Company/Title can't be parsed.
"""

import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

log = logging.getLogger("kian.tools.resume_writer")

DEFAULT_OUTPUT_DIR = Path.home() / "Documents" / "resume"


def _safe_filename(s: str, max_len: int = 40) -> str:
    """Sanitize a string for use in a filename."""
    s = re.sub(r"[^\w\s-]", "", s or "").strip()
    s = re.sub(r"\s+", "_", s)
    return s[:max_len] or "Job"


def build_filename(company: Optional[str], job_title: Optional[str],
                    owner_name: str = "the owner") -> str:
    """Produce: the owner_<Company>_<Title>_resume.docx"""
    parts = [_safe_filename(owner_name)]
    if company:
        parts.append(_safe_filename(company))
    if job_title:
        parts.append(_safe_filename(job_title))
    if len(parts) == 1:
        parts.append(datetime.now().strftime("%Y%m%d-%H%M"))
    return "_".join(parts) + "_resume.docx"


def write_resume(
    resume: dict,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    company: Optional[str] = None,
    job_title: Optional[str] = None,
    tailored_summary: Optional[str] = None,
) -> Path:
    """Write the resume to a .docx file. Returns the path.

    If `tailored_summary` is given, it replaces the resume's default summary.
    """
    try:
        from docx import Document
        from docx.shared import Pt, Inches
        from docx.enum.text import WD_ALIGN_PARAGRAPH
    except ImportError as e:
        raise RuntimeError(
            "python-docx not installed. Run: pip install python-docx"
        ) from e

    output_dir.mkdir(parents=True, exist_ok=True)
    fname = build_filename(company, job_title)
    out_path = output_dir / fname

    doc = Document()
    # Tight margins so resume fits on one page
    for section in doc.sections:
        section.left_margin = Inches(0.6)
        section.right_margin = Inches(0.6)
        section.top_margin = Inches(0.5)
        section.bottom_margin = Inches(0.5)

    # ── Header: name centered, large, bold
    name = resume.get("full_name") or f"{resume.get('first_name','')} {resume.get('last_name','')}".strip()
    h = doc.add_paragraph()
    h.alignment = WD_ALIGN_PARAGRAPH.CENTER
    name_run = h.add_run(name.upper())
    name_run.bold = True
    name_run.font.size = Pt(16)

    # ── Contact line
    contact_bits = []
    if resume.get("phone"):
        contact_bits.append(resume["phone"])
    if resume.get("city") and resume.get("state"):
        contact_bits.append(f"{resume['city']}, {resume['state']}")
    if resume.get("email"):
        contact_bits.append(resume["email"])
    if resume.get("linkedin"):
        contact_bits.append(resume["linkedin"])
    if contact_bits:
        c = doc.add_paragraph(" ⋄ ".join(contact_bits))
        c.alignment = WD_ALIGN_PARAGRAPH.CENTER
        for run in c.runs:
            run.font.size = Pt(9)

    # ── Tailored summary (this is the per-job differentiator)
    summary = tailored_summary or resume.get("summary", "")
    if summary:
        doc.add_paragraph()
        _heading(doc, "SUMMARY")
        s_par = doc.add_paragraph(summary)
        for run in s_par.runs:
            run.font.size = Pt(10)

    # ── Skills
    skills = resume.get("skills", "")
    if skills:
        _heading(doc, "SKILLS")
        sk_par = doc.add_paragraph(str(skills))
        for run in sk_par.runs:
            run.font.size = Pt(10)

    # ── Experience / projects (raw from resume; user can edit)
    if resume.get("current_title") or resume.get("current_company"):
        _heading(doc, "EXPERIENCE")
        exp_par = doc.add_paragraph()
        exp_par.add_run(f"{resume.get('current_title','')}").bold = True
        exp_par.add_run(f"  –  {resume.get('current_company','')}")
        if resume.get("years_experience"):
            doc.add_paragraph(f"{resume['years_experience']} years experience.")

    # ── Education (placeholder — user adds detail by editing the docx or resume.json)
    _heading(doc, "EDUCATION")
    doc.add_paragraph("M.S. Data Science — Montclair State University (expected 2025)")
    doc.add_paragraph("B.S. Computer Science — KL University (2018-2022)")

    # ── Footer marker so we know KIAN wrote it
    f = doc.add_paragraph()
    f.alignment = WD_ALIGN_PARAGRAPH.CENTER
    fr = f.add_run(f"Tailored {datetime.now().strftime('%Y-%m-%d')}"
                    + (f" for {company}" if company else ""))
    fr.font.size = Pt(7)
    fr.italic = True

    doc.save(out_path)
    log.info("wrote %s", out_path)
    return out_path


def _heading(doc, text: str):
    """Mini section heading."""
    from docx.shared import Pt
    p = doc.add_paragraph()
    r = p.add_run(text)
    r.bold = True
    r.font.size = Pt(11)
