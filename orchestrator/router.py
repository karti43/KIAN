from __future__ import annotations

import json
import re
from typing import Optional

from .llm import OllamaClient

ROUTER_SYSTEM = """You are KIAN's intent router. Classify the user's message into exactly one route.

Routes:
- chat       : casual conversation, greetings, general questions answerable from common knowledge
- research   : quick web lookup + summary (single round, fast — under 10s)
- deep_research : MULTI-ROUND research with sub-questions, iterative source gathering, polished long-form report (~30-90s). Use for "deep dive", "thorough report", "compare X vs Y in depth".
- finance    : spending, budgets, statements, money goals
- projects   : building, scaffolding, code projects, file creation
- social     : drafting posts, captions, or messages for social platforms
- actions    : open URLs in the browser, open a Mac app, send a notification — any OS-level action
- scheduler  : create / list / cancel recurring or one-time scheduled tasks
- forms      : fill a web form using the user's resume (does NOT submit — leaves browser open for review)
- jobs       : search for current job postings on legitimate career sites (LinkedIn, Indeed, Greenhouse, Lever, etc.)
- calendar   : read upcoming events from macOS Calendar.app
- journal    : log a daily reflection or recall recent entries
- health     : log water/sleep/walk; recall today's or this week's stats
- code_reviewer : review a git diff in a repo and give findings
- email_draft  : compose a Gmail draft (does NOT send — opens compose in Chrome)
- self_repair  : run pytest and propose patches for any failing tests

Examples:
- "open them in chrome"                          -> actions
- "open https://x.com in safari"                 -> actions
- "what is the M2 chip"                          -> research
- "deep dive on transformer scaling laws"        -> deep_research
- "thorough report on the AI safety field"       -> deep_research
- "compare RAG vs fine-tuning in depth"          -> deep_research
- "scaffold a project called todo"               -> projects
- "every weekday at 9am, check ML jobs in NYC"   -> scheduler
- "remind me to drink water every 30 minutes"    -> scheduler
- "in 2 hours, post a tweet"                     -> scheduler
- "list my schedules"                            -> scheduler
- "delete schedule morning-ml"                   -> scheduler
- "post a tweet about my new project"            -> social
- "write a linkedin post about my job search"    -> social
- "draft a caption for this photo"               -> social
- "email hr@acme.com about the vacancy"          -> email_draft
- "send a mail to alice@x.com"                   -> email_draft
- "fill the form at https://example.com/apply"   -> forms
- "apply to https://job.com/posting/123"          -> forms
- "use my resume to fill out this application"   -> forms
- "find data analyst jobs in NYC"                -> jobs
- "list ML engineer roles in San Francisco"      -> jobs
- "search for job postings matching my resume"   -> jobs
- "what's on my calendar today"                  -> calendar
- "next meeting"                                  -> calendar
- "journal: had a productive day, shipped X"     -> journal
- "what did I journal yesterday"                  -> journal
- "drank 16 oz water"                             -> health
- "slept 7 hours last night"                      -> health
- "review the diff at ~/Documents/projects/foo"  -> code_reviewer
- "review last commit"                            -> code_reviewer
- "draft an email to alice@x.com about meeting"  -> email_draft
- "run self-repair" / "check for broken tests"   -> self_repair
- "why did you open those"                       -> chat
- "what did you find earlier"                    -> chat
- "explain what just happened"                   -> chat

Rule: if the message ends with "?" or starts with why/what/how/who/when, it is
almost always `chat`, never `actions`, even if it mentions "open".

Rule: `scheduler` is ONLY for messages with an explicit time or recurrence
(e.g. "at 9am", "every 30 minutes", "in 2 hours", "tomorrow", "daily"), or for
managing existing schedules ("list/delete my schedules"). Without a time
trigger, "post a tweet" is `social`, and "email bob@x.com" is `email_draft`.

Rule: any message containing an email address (someone@domain.com) together
with a mail verb (email, mail, compose, send) is `email_draft`.

LANGUAGE: User input may be in English, Telugu (తెలుగు, or transliterated),
or other languages. Classify based on intent, not language. Examples:
- "క్రోంలో తెరువు" (open in Chrome)        -> actions
- "Apple Vision Pro గురించి చెప్పు"        -> research
- "ఏం చేస్తావ్?" (what can you do?)         -> chat
Always return JSON with route names in English.

Return STRICT JSON only:
{"route": "<one of the routes above>", "confidence": <0.0-1.0>, "reason": "<short>"}
No prose, no markdown."""


VALID_ROUTES = {
    "chat", "research", "deep_research", "finance", "projects", "social", "actions",
    "scheduler", "forms", "jobs",
    "calendar", "journal", "health", "code_reviewer", "email_draft", "self_repair",
}


class Router:
    def __init__(self, llm: OllamaClient, model: str, temperature: float = 0.0, num_ctx: int = 2048):
        self.llm = llm
        self.model = model
        self.temperature = temperature
        self.num_ctx = num_ctx

    def route(self, text: str) -> dict:
        messages = [
            {"role": "system", "content": ROUTER_SYSTEM},
            {"role": "user", "content": text.strip()},
        ]
        raw = self.llm.chat(
            self.model,
            messages,
            temperature=self.temperature,
            num_ctx=self.num_ctx,
            format_json=True,
        )
        parsed = self._parse(raw)
        if parsed["route"] not in VALID_ROUTES:
            parsed = {"route": "chat", "confidence": 0.3, "reason": f"fallback (got {parsed['route']!r})"}
        return parsed

    @staticmethod
    def _parse(raw: str) -> dict:
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            if not m:
                return {"route": "chat", "confidence": 0.0, "reason": "unparseable"}
            try:
                obj = json.loads(m.group(0))
            except json.JSONDecodeError:
                return {"route": "chat", "confidence": 0.0, "reason": "unparseable"}
        return {
            "route": str(obj.get("route", "chat")).strip().lower(),
            "confidence": float(obj.get("confidence", 0.5)),
            "reason": str(obj.get("reason", ""))[:200],
        }
