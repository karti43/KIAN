from __future__ import annotations

"""Jobs agent — a thin BRIDGE to the kian-jobs pipeline.

KIAN used to run its own JobSpy scraper here, which duplicated kian-jobs. There
is now ONE job pipeline (kian-jobs, ~/kian-jobs, dashboard on :5001); KIAN
orchestrates and guides it. This agent:

  • pulls specific job URLs from the message → runs the deep-dive (gimme)
  • otherwise triggers a fresh scrape and points to the Jobs tab

The old JobSpy implementation is preserved in agents/jobs_legacy.py for
reference but is no longer wired into the orchestrator.
"""

import logging
import re

from tools import kianjobs

from .base import Agent, AgentResult

log = logging.getLogger("kian.agents.jobs")

_URL_RE = re.compile(r"https?://[^\s)>\"']+")


def _clean_query(text: str) -> str:
    """Reduce 'find me remote data analyst jobs in NJ' → 'remote data analyst'."""
    t = text.lower()
    t = re.sub(r"\b(find|search|list|show|get|give)\s+(me\s+)?", "", t)
    t = re.sub(r"\b(jobs?|postings?|openings?|roles?|positions?|vacancies)\b", "", t)
    t = re.sub(r"\bin\s+[a-z .,]+$", "", t)  # trailing location
    t = re.sub(r"\bfor me\b|\bplease\b", "", t)
    return re.sub(r"\s+", " ", t).strip(" ,.")


class JobsAgent(Agent):
    name = "jobs"

    def run(self, user_text: str, recent, recalled) -> AgentResult:
        if not kianjobs.installed():
            return AgentResult(direct_answer=(
                "The kian-jobs pipeline isn't installed (expected at ~/kian-jobs). "
                "That's the single source for job search now."
            ))

        # Make sure the pipeline/dashboard is running.
        up = kianjobs.start_dashboard(wait_seconds=6.0)
        urls = _URL_RE.findall(user_text)

        if not up:
            return AgentResult(direct_answer=(
                "Starting the kian-jobs pipeline is taking a moment. Open the "
                "**Jobs** tab and click ▶ *Launch deep-dive dashboard*, then ask again."
            ))

        # Specific links → per-URL deep dive (fetch JD → score → tailor → PDF).
        if urls:
            try:
                r = kianjobs.trigger_gimme(urls)
                n = r.get("started", len(urls))
                return AgentResult(
                    direct_answer=(
                        f"On it — running the deep-dive on {n} link(s): fetch JD → "
                        f"score → tailor your resume → PDF. Watch progress in the "
                        f"**Jobs** tab; tailored resumes land in kian-jobs/output."
                    ),
                    urls=urls,
                    facts=[f"Started kian-jobs deep-dive on {n} link(s)"],
                )
            except Exception as e:
                log.warning("gimme trigger failed: %s", e)
                return AgentResult(direct_answer=f"Couldn't start the deep-dive: {e}")

        # No links → (a) pull LIVE results from the open remote boards now, and
        # (b) trigger the kian-jobs scrape (LinkedIn/Indeed/Glassdoor) in the bg.
        query = _clean_query(user_text)
        board_lines, board_urls = "", []
        try:
            from tools.remote_boards import search as board_search
            # These boards are all-remote, so drop "remote" from the query — it
            # only broadens the match and drowns out the actual role.
            bq = re.sub(r"\bremote\b", "", query or "data analyst").strip() or "data analyst"
            hits = board_search(bq, limit=6)
            if hits:
                board_urls = [h["url"] for h in hits if h["url"]]
                board_lines = "\n".join(
                    f"• **{h['title']}** — {h['company']} ({h['source']})\n  {h['url']}"
                    for h in hits[:8])
        except Exception as e:
            log.warning("remote board search failed: %s", e)
        try:
            kianjobs.trigger_scrape(mode="fresh")
            scrape_note = ("\n\nAlso kicked off a full scrape (LinkedIn/Indeed/Glassdoor + "
                           "ATS boards, scored vs your resume) — results populate the **Jobs** tab.")
        except Exception:
            scrape_note = ""
        if board_lines:
            return AgentResult(
                direct_answer=(f"Live openings from the open remote boards for "
                               f"**{query or 'your search'}**:\n\n{board_lines}{scrape_note}"),
                urls=board_urls,
                facts=[f"Found {len(board_urls)} live remote-board jobs for {query!r}"],
            )
        try:
            return AgentResult(direct_answer=(
                "Kicked off a fresh scrape via the kian-jobs pipeline. Results "
                "populate the **Jobs** tab. Paste specific job links to deep-dive them."))
        except Exception as e:
            log.warning("scrape trigger failed: %s", e)
            return AgentResult(direct_answer=(
                f"Couldn't reach the kian-jobs pipeline ({e}). Open the **Jobs** tab "
                f"and launch the deep-dive dashboard."
            ))
