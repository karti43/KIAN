from __future__ import annotations

import logging
import re
import webbrowser
from pathlib import Path

from tools.fs import write_file

from .base import Agent, AgentResult

log = logging.getLogger("kian.agents.projects")

ROOT = Path(__file__).resolve().parent.parent

_WEBSITE_RE = re.compile(
    r"(?:build|make|create|generate|design)\s+(?:me\s+)?(?:a\s+)?"
    r"(?:website|web\s?site|webpage|web\s?page|landing\s?page|site)\s*"
    r"(?:for|about|on|:)?\s*(.*)",
    re.IGNORECASE,
)


def _slug(text: str) -> str:
    s = "-".join(re.findall(r"[a-z0-9]+", text.lower())[:4])
    return s or "site"


class ProjectsAgent(Agent):
    name = "projects"

    def run(self, user_text: str, recent, recalled) -> AgentResult:
        # ── 1. "build a website for X" → actually generate a real HTML site ──
        m = _WEBSITE_RE.search(user_text)
        if m:
            return self._build_website(m.group(1).strip() or "a small business", user_text)

        # ── 2. "scaffold a project called X" → code project stub ──
        m = re.search(
            r"(?:scaffold|create|new project|init)\s+(?:a\s+)?(?:project\s+)?"
            r"(?:called\s+|named\s+)?([\w\-]+)",
            user_text, flags=re.I)
        if not m:
            return AgentResult(direct_answer=(
                "I can build things two ways:\n"
                "  • **build a website for <topic>** — I'll generate a real HTML site and open it.\n"
                "  • **scaffold a project called <name>** — a starter code project."))
        name = m.group(1)
        root = Path.home() / "Documents" / "projects" / name
        try:
            write_file(str(root / "README.md"), f"# {name}\n\nScaffolded by KIAN.\n")
            write_file(str(root / ".gitignore"), ".venv/\n__pycache__/\n*.pyc\n.DS_Store\n")
            write_file(str(root / "main.py"),
                       'def main():\n    print("hello from {0}")\n\n'
                       'if __name__ == "__main__":\n    main()\n'.format(name))
        except FileExistsError:
            return AgentResult(direct_answer=f"Project '{name}' already exists at {root}.")
        return AgentResult(
            direct_answer=f"Scaffolded project '{name}' at {root}.\nFiles: README.md, .gitignore, main.py",
            facts=[f"User created project {name} at {root}"])

    def _build_website(self, topic: str, full_text: str) -> AgentResult:
        # A reference URL, if given, is a style hint only (I can't SEE it locally).
        ref = re.search(r"https?://\S+", full_text)
        ref_note = f" Take loose style inspiration from {ref.group(0)} (you can't see it — just infer the vibe)." if ref else ""
        prompt = (
            "Create a COMPLETE, single-file, responsive HTML website. Rules:\n"
            f"- Topic/business: {topic}.{ref_note}\n"
            "- Modern, clean, professional. Inline <style> only. NO external libraries, "
            "NO external images (use CSS gradients, colors, and emoji for visuals).\n"
            "- Include: a sticky top nav, a hero section with a headline + call-to-action "
            "button, a section of 3 product/feature cards, an 'about' blurb, and a footer "
            "with contact info.\n"
            "- Return ONLY raw HTML starting with <!DOCTYPE html>. No commentary, no markdown fences."
        )
        try:
            model = self.planner.model if self.planner else None
            html = self.planner.llm.generate(model, prompt, temperature=0.5, num_ctx=8192)
        except Exception as e:
            log.warning("website generation failed: %s", e)
            return AgentResult(direct_answer=f"Couldn't generate the site: {e}")

        # Strip markdown fences / any prose before <!DOCTYPE or <html>.
        html = html.strip()
        html = re.sub(r"^```(?:html)?\s*|\s*```$", "", html, flags=re.IGNORECASE).strip()
        i = html.lower().find("<!doctype")
        if i < 0:
            i = html.lower().find("<html")
        if i > 0:
            html = html[i:]
        if "<html" not in html.lower():
            return AgentResult(direct_answer=(
                "The model didn't return usable HTML (the local 3B struggles with full pages — "
                "switch the planner model to qwen2.5:7b in the header for better results)."))

        out_dir = ROOT / "output" / "websites"
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{_slug(topic)}.html"
        path.write_text(html)
        try:
            webbrowser.open(f"file://{path}")
        except Exception:
            pass
        return AgentResult(
            direct_answer=(
                f"✅ Built a website for **{topic}** and opened it in your browser.\n"
                f"Saved to: {path}\n"
                f"({len(html)} chars) — edit it or ask me to change the colors/sections. "
                f"Note: this is a real static site, not a clone of a live store."),
            facts=[f"Built website for {topic} at {path}"])
