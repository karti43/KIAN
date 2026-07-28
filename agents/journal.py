from __future__ import annotations

"""Journal agent — daily reflections stored as memory facts.

Routes:
  "journal: <text>"               → store as a journal fact
  "what did I journal yesterday"  → recall recent entries
  "weekly recap"                  → summarize last 7 days
"""

import logging
import re
import time
from datetime import datetime, timedelta

from .base import Agent, AgentResult

log = logging.getLogger("kian.agents.journal")

JOURNAL_KIND = "journal"

PROMPT_OPENERS = [
    "What's on your mind, the owner?",
    "What went well today, boss?",
    "Anything bugging you, bro?",
    "One thing you learned today?",
    "Win of the day?",
]


class JournalAgent(Agent):
    name = "journal"

    def run(self, user_text: str, recent, recalled) -> AgentResult:
        t = user_text.lower().strip()

        # Recall — yesterday / recent / last N days
        if any(k in t for k in ("yesterday", "recent journal", "what did i journal",
                                  "show my journal", "show journal", "last journal")):
            return self._recall_recent(days=2)

        if "weekly recap" in t or "this week's journal" in t or "weeks journal" in t:
            return self._weekly_recap()

        # Explicit entry: "journal: ..." or "journal that ..."
        m = re.match(r"^journal\s*[:\-]\s*(.+)$", user_text, re.IGNORECASE | re.DOTALL)
        if not m:
            m = re.match(r"^journal\s+that\s+(.+)$", user_text, re.IGNORECASE | re.DOTALL)
        if not m:
            m = re.match(r"^(?:add|log)\s+(?:to\s+)?(?:my\s+)?journal\s*[:\-]?\s*(.+)$",
                          user_text, re.IGNORECASE | re.DOTALL)

        if m:
            entry = m.group(1).strip()
            return self._store_entry(entry)

        # Prompt mode — no entry yet, no recall request
        opener = PROMPT_OPENERS[int(time.time()) % len(PROMPT_OPENERS)]
        return AgentResult(direct_answer=(
            f"{opener}\n\n"
            "Reply with 'journal: <your reflection>' and I'll log it."
        ))

    def _store_entry(self, text: str) -> AgentResult:
        # Note: this method writes via the orchestrator's memory layer.
        # We don't have direct access here — instead return facts and let
        # the orchestrator persist them.
        ts = datetime.now().strftime("%Y-%m-%d %H:%M")
        return AgentResult(
            direct_answer=f"Logged in your journal ({ts}). Anything else?",
            facts=[f"[journal {ts}] {text[:500]}"],
        )

    def _recall_recent(self, days: int = 2) -> AgentResult:
        # Recall has to come from the orchestrator's memory; the agent
        # doesn't talk to it directly here. Return a stub that the planner
        # can flesh out using the recalled list it's given on each turn.
        return AgentResult(tool_context=(
            f"(journal: looking for entries from the last {days} day(s). "
            "If recalled memory below has [journal ...] entries, summarize them. "
            "If not, say 'no journal entries in that window'.)"
        ))

    def _weekly_recap(self) -> AgentResult:
        return AgentResult(tool_context=(
            "(journal: produce a weekly recap. Look through recalled memory "
            "for [journal ...] entries from the last 7 days; pull themes, wins, "
            "stuck points. Be honest, not flattering.)"
        ))
