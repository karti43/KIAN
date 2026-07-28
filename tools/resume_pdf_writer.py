from __future__ import annotations

"""Generate a tailored resume PDF with the owner's naming convention.

Naming: the owner_K_{role}_{coShort}_resume.pdf
  - role: slugged (Senior Data Analyst → Senior_Data_Analyst)
  - coShort: first 3-4 letters of company name (uppercase if short)
  - saved to ~/Documents/jobs/resumes/

PDF is generated via ReportLab using the user's resume.json fields with
tailored summary + cover letter.
"""

import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

log = logging.getLogger("kian.tools.resume_pdf_writer")

RESUMES_DIR = Path.home() / "Documents" / "jobs" / "resumes"
OWNER_PREFIX = "the owner_K"


def _slug(s: str, max_len: int = 30) -> str:
    s = re.sub(r"[^\w\s-]", "", (s or "").strip())
    s = re.sub(r"\s+", "_", s)
    return s[:max_len] or "Job"


def _company_short(company: str) -> str:
    """3-4 letter abbreviation. Acme→ACM, Acme Corp→AC, Google→GOO, OpenAI→OPE."""
    if not company:
        return "Co"
    # Strip Inc/LLC/Corp suffixes, take first word
    cleaned = re.sub(r"\b(Inc|LLC|Corp|Corporation|Ltd|Limited|Company|Co)\.?\b", "",
                      company, flags=re.IGNORECASE).strip()
    words = re.findall(r"[A-Za-z]+", cleaned)
    if not words:
        return "Co"
    if len(words) == 1:
        # Single word: first 3-4 letters
        w = words[0]
        return (w[:4] if len(w) >= 4 else w).upper()
    # Multi-word: first 2 letters of first 2 words, or initials if 3+ words
    if len(words) >= 3:
        return "".join(w[0] for w in words[:4]).upper()
    return (words[0][:2] + words[1][:2]).upper()


def build_filename(role: str, company: str) -> str:
    """the owner_K_Senior_Data_Analyst_GOO_resume.pdf"""
    role_slug = _slug(role)
    co_short = _company_short(company)
    return f"{OWNER_PREFIX}_{role_slug}_{co_short}_resume.pdf"


def write_pdf(
    resume: dict,
    role: str,
    company: str,
    tailored_summary: Optional[str] = None,
    tailored_cover_letter: Optional[str] = None,
    output_dir: Path = RESUMES_DIR,
) -> Path:
    """Render the resume PDF and return its path."""
    try:
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import inch
        from reportlab.platypus import (
            SimpleDocTemplate, Paragraph, Spacer, HRFlowable
        )
        from reportlab.lib.enums import TA_CENTER, TA_LEFT
    except ImportError as e:
        raise RuntimeError("reportlab not installed. Run: pip install reportlab") from e

    output_dir.mkdir(parents=True, exist_ok=True)
    fname = build_filename(role, company)
    out_path = output_dir / fname

    doc = SimpleDocTemplate(
        str(out_path), pagesize=letter,
        leftMargin=0.6 * inch, rightMargin=0.6 * inch,
        topMargin=0.5 * inch, bottomMargin=0.5 * inch,
    )

    styles = getSampleStyleSheet()
    name_style = ParagraphStyle("Name", parent=styles["Heading1"],
                                  alignment=TA_CENTER, fontSize=18, spaceAfter=2)
    contact_style = ParagraphStyle("Contact", parent=styles["Normal"],
                                     alignment=TA_CENTER, fontSize=9, spaceAfter=10)
    section_style = ParagraphStyle("Section", parent=styles["Heading2"],
                                     fontSize=11, spaceAfter=4, spaceBefore=8,
                                     textColor="#1F4E79")
    body_style = ParagraphStyle("Body", parent=styles["Normal"],
                                  fontSize=10, leading=13, spaceAfter=4)
    footer_style = ParagraphStyle("Footer", parent=styles["Normal"],
                                    fontSize=7, alignment=TA_CENTER,
                                    textColor="#808080")

    story = []
    full_name = resume.get("full_name") or "the owner"
    story.append(Paragraph(full_name.upper(), name_style))

    contact_bits = []
    for k in ("phone", "city", "state"):
        v = resume.get(k)
        if v:
            contact_bits.append(str(v))
    if resume.get("city") and resume.get("state"):
        contact_bits = [resume.get("phone", "")] if resume.get("phone") else []
        contact_bits.append(f"{resume['city']}, {resume['state']}")
    if resume.get("email"):
        contact_bits.append(resume["email"])
    if resume.get("linkedin"):
        contact_bits.append(resume["linkedin"])
    story.append(Paragraph(" ⋄ ".join(filter(None, contact_bits)), contact_style))
    story.append(HRFlowable(width="100%", color="#305496", thickness=1, spaceAfter=4))

    if tailored_summary or resume.get("summary"):
        story.append(Paragraph("SUMMARY", section_style))
        story.append(Paragraph(tailored_summary or resume.get("summary", ""), body_style))

    if resume.get("skills"):
        story.append(Paragraph("SKILLS", section_style))
        story.append(Paragraph(str(resume["skills"]), body_style))

    if resume.get("current_title") or resume.get("current_company"):
        story.append(Paragraph("EXPERIENCE", section_style))
        ttl = resume.get("current_title", "")
        co = resume.get("current_company", "")
        yrs = resume.get("years_experience", "")
        line = f"<b>{ttl}</b> – {co}"
        if yrs:
            line += f" ({yrs}+ years)"
        story.append(Paragraph(line, body_style))

    story.append(Paragraph("EDUCATION", section_style))
    story.append(Paragraph(
        "M.S. Data Science — Montclair State University (expected 2025)<br/>"
        "B.S. Computer Science — KL University (2018-2022)",
        body_style,
    ))

    if tailored_cover_letter:
        story.append(Spacer(1, 0.1 * inch))
        story.append(Paragraph("COVER LETTER", section_style))
        story.append(Paragraph(tailored_cover_letter, body_style))

    story.append(Spacer(1, 0.15 * inch))
    story.append(Paragraph(
        f"Tailored for {company or 'this role'} — {datetime.now():%Y-%m-%d}",
        footer_style,
    ))

    doc.build(story)
    log.info("wrote %s", out_path)
    return out_path


# ── LaTeX output (Overleaf-ready, pixel-perfect for human review) ───────────

def _tex_escape(s: str) -> str:
    if not s:
        return ""
    for a, b in [("\\", r"\textbackslash{}"), ("&", r"\&"), ("%", r"\%"),
                 ("$", r"\$"), ("#", r"\#"), ("_", r"\_"), ("{", r"\{"),
                 ("}", r"\}"), ("~", r"\textasciitilde{}"), ("^", r"\textasciicircum{}")]:
        s = s.replace(a, b)
    return s


def write_tex(resume: dict, role: str, company: str,
              output_dir: Path = RESUMES_DIR) -> Path:
    """Write a clean single-column ATS-safe LaTeX resume. Drop into Overleaf
    (free) to compile a pixel-perfect PDF. Filename mirrors the PDF naming."""
    output_dir.mkdir(parents=True, exist_ok=True)
    fname = build_filename(role, company).replace("_resume.pdf", "_resume.tex")
    out = output_dir / fname
    e = _tex_escape
    name = resume.get("full_name", "the owner")
    contact = " $\\cdot$ ".join(filter(None, [
        e(resume.get("phone", "")),
        e(f"{resume.get('city','')}, {resume.get('state','')}".strip(", ")),
        e(resume.get("email", "")),
        e(resume.get("linkedin", "")),
    ]))
    tex = r"""\documentclass[11pt]{article}
\usepackage[margin=0.6in]{geometry}
\usepackage{enumitem}
\usepackage{titlesec}
\usepackage[hidelinks]{hyperref}
\pagenumbering{gobble}
\titleformat{\section}{\large\bfseries}{}{0pt}{}[\titlerule]
\titlespacing{\section}{0pt}{8pt}{4pt}
\setlist[itemize]{leftmargin=1.2em, itemsep=1pt, topsep=2pt}
\begin{document}
\begin{center}
{\LARGE \textbf{""" + e(name.upper()) + r"""}}\\[3pt]
{\small """ + contact + r"""}
\end{center}
\section*{Summary}
""" + e(resume.get("summary", "")) + r"""
\section*{Skills}
""" + e(str(resume.get("skills", ""))) + r"""
\section*{Experience}
\textbf{""" + e(resume.get("current_title", "")) + r"""} \hfill """ + e(resume.get("current_company", "")) + r"""
\section*{Education}
M.S. Data Science, Montclair State University (expected 2025)\\
B.S. Computer Science, KL University (2018--2022)
"""
    if resume.get("cover_letter"):
        tex += "\n\\section*{Cover Note}\n" + e(resume["cover_letter"]) + "\n"
    tex += "\\end{document}\n"
    out.write_text(tex)
    return out
