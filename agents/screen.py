from __future__ import annotations

"""Screen agent — reads what's on screen (OCR) and answers about it.

"what's on my screen", "read my screen and find the recruiter's email",
"summarize what I'm looking at".
"""

import logging
import re

from tools.screen import read_screen

from .base import Agent, AgentResult

log = logging.getLogger("kian.agents.screen")

# Strip the "read my screen" framing so what's left is the actual question.
_STRIP = re.compile(
    r"\b(read|look at|check|capture|scan|what'?s on|whats on)\s+"
    r"(my|the|this)?\s*screen\b|\bon (my|the) screen\b|\bscreen\b",
    re.IGNORECASE,
)


class ScreenAgent(Agent):
    name = "screen"

    def run(self, user_text: str, recent, recalled) -> AgentResult:
        res = read_screen()
        if not res["ok"]:
            return AgentResult(direct_answer=f"Couldn't read the screen. {res['error']}")
        screen_text = res["text"].strip()
        if not screen_text:
            return AgentResult(direct_answer="I captured the screen but found no readable text on it.")

        # What does he actually want to know about it?
        question = _STRIP.sub("", user_text).strip(" ,.?and") or "What is on the screen?"

        if self.planner is None:
            return AgentResult(direct_answer=f"On-screen text:\n\n{screen_text[:1500]}")

        answer = self.planner.answer(
            question, recent=recent, recalled=[],
            tool_context=(f"This is the text currently visible on the user's screen "
                          f"(OCR):\n\"\"\"\n{screen_text[:6000]}\n\"\"\""),
            lang_pref={"lang": "en", "script": "native"},
        )
        return AgentResult(direct_answer=answer,
                           facts=[], tool_context={"chars": len(screen_text)})
