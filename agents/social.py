from __future__ import annotations

from .base import Agent, AgentResult


class SocialAgent(Agent):
    name = "social"

    def run(self, user_text: str, recent, recalled) -> AgentResult:
        prompt = (
            "You are drafting a single short social post (under 280 characters) for the user. "
            "Tone: clear, human, no hashtags unless asked, no emojis unless asked. "
            "Do NOT post anywhere — only draft.\n\n"
            f"User brief: {user_text.strip()}\n\nDraft:"
        )
        draft = self.planner.llm.generate(
            self.planner.model,
            prompt,
            temperature=0.7,
            num_ctx=2048,
        )
        return AgentResult(
            direct_answer=f"Draft (not posted):\n\n{draft}",
            facts=[f"Drafted social post about: {user_text[:120]}"],
        )
