from __future__ import annotations

"""Email-draft agent — composes draft emails in Gmail via Chrome AppleScript.

Opens https://mail.google.com/mail/u/0/?fs=1&tf=cm with To/Subject/Body
prefilled via URL params. Does NOT send — leaves the compose window open
for the owner to review and hit Send.

Routes:
  "draft an email to alice@example.com about meeting on Friday"
  "email bob@x.com subject Re: launch body Looks great"
"""

import logging
import re
from urllib.parse import quote

from tools import chrome_apple

from .base import Agent, AgentResult

log = logging.getLogger("kian.agents.email_draft")

EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")

# Filler that people put around an email request. We strip these so what's
# left is the *brief* — what the email should be about — not literal body text.
# Order matters: longer phrases first.
_FILLER_RE = re.compile(
    r"^\s*(?:"
    r"open\s+(?:my\s+)?gmail\b|open\s+gmail\b|in\s+gmail\b|gmail\b|"
    r"(?:go\s+)?compose\b|draft(?:ing)?\b|write\b|"
    r"send\s+(?:an?\s+)?(?:e-?mail|mail)\b|"
    r"(?:an?\s+)?(?:e-?mail|mail)\b|"
    r"(?:to|for)\b|please\b|and\b"
    r")",
    re.IGNORECASE,
)


def _clean_brief(text: str) -> str:
    """Reduce a loose request like
        'open gmail, send mail to X "compose, job vacancy"'
    (recipient already removed) down to the brief: 'job vacancy'."""
    t = text.strip()
    # Peel filler tokens from the front, repeatedly, across comma boundaries.
    prev = None
    while t and t != prev:
        prev = t
        t = _FILLER_RE.sub("", t, count=1).strip()
        # Strip leading quotes/punctuation too, so a quote can't block the
        # loop before we reach the real filler behind it ("… \"compose, X\"").
        t = t.lstrip(" ,:;-–—\"'“”‘’")
    # Drop any remaining surrounding quotes and stray punctuation.
    t = t.strip().strip('"“”‘’\'')
    t = re.sub(r"\s+", " ", t).strip(" ,.")
    return t


def _parse_subject_body(text: str) -> tuple[str, str]:
    """Only used for EXPLICIT 'subject:'/'body:' markers. Everything else is
    treated as a brief and drafted by the LLM (see run())."""
    sub_m = re.search(r"\bsubject[:\s]+(.+?)(?:\s+body[:\s]+|$)", text, re.IGNORECASE)
    body_m = re.search(r"\bbody[:\s]+(.+)$", text, re.IGNORECASE | re.DOTALL)
    if sub_m and body_m:
        return sub_m.group(1).strip().rstrip(",."), body_m.group(1).strip()
    return "", ""


def _compose_url(to: str, subject: str, body: str) -> str:
    base = "https://mail.google.com/mail/u/0/?fs=1&tf=cm&view=cm"
    parts = [f"to={quote(to)}"]
    if subject:
        parts.append(f"su={quote(subject)}")
    if body:
        parts.append(f"body={quote(body)}")
    return base + "&" + "&".join(parts)


SIGN_OFF_DEFAULT = "\n\nThanks,\nthe owner"


class EmailDraftAgent(Agent):
    name = "email_draft"

    def _draft_from_brief(self, to: str, brief: str) -> tuple[str, str]:
        """Turn a short brief (e.g. 'job vacancy') into a real subject + body.
        Falls back to sensible defaults if the LLM is unavailable."""
        brief = (brief or "").strip()
        if not brief:
            # Nothing to go on — leave a friendly stub for the user to fill.
            return "", "Hi,\n\n\n" + SIGN_OFF_DEFAULT.lstrip("\n")

        if self.planner is None:
            subj = brief[:80].strip().capitalize()
            return subj, f"Hi,\n\nI'm reaching out regarding {brief}.\n" + SIGN_OFF_DEFAULT

        prompt = (
            "You are writing a short, professional email FOR the owner.\n"
            f"Recipient: {to}\n"
            f"What the email is about (brief): {brief}\n\n"
            "Write a fitting SUBJECT line and a 3-5 sentence BODY. Do NOT include "
            "a greeting line or a sign-off — those are added automatically. "
            "If the brief is a topic like 'job vacancy', write a polite inquiry about it.\n\n"
            'Return STRICT JSON only: {"subject": "...", "body": "..."}'
        )
        try:
            import json as _json
            raw = self.planner.llm.generate(
                self.planner.model, prompt, temperature=0.4, num_ctx=2048,
            ).strip()
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            obj = _json.loads(m.group(0) if m else raw)
            subject = str(obj.get("subject", "")).strip().strip('"')[:120]
            core = str(obj.get("body", "")).strip().strip('"')
            if subject and core:
                body = f"Hi,\n\n{core}" + SIGN_OFF_DEFAULT
                return subject, body
        except Exception as e:
            log.warning("email draft LLM failed (%s); using fallback", e)
        subj = brief[:80].strip().capitalize()
        return subj, f"Hi,\n\nI'm reaching out regarding {brief}.\n" + SIGN_OFF_DEFAULT

    def run(self, user_text: str, recent, recalled) -> AgentResult:
        emails = EMAIL_RE.findall(user_text)
        if not emails:
            return AgentResult(direct_answer=(
                "Need a recipient email. Try:\n"
                "  draft an email to alice@example.com about <topic>\n"
                "  email bob@x.com subject Re: launch body Looks great"
            ))
        to = emails[0]

        # Strip the recipient out, then reduce the rest to a *brief* — the
        # topic of the email — not literal body text.
        cleaned = re.sub(re.escape(to), "", user_text)

        # Explicit "subject:/body:" wins if the user was precise.
        subject, body = _parse_subject_body(cleaned)
        brief = _clean_brief(cleaned) if not (subject and body) else ""

        if not (subject and body):
            # Draft a real email from the brief. This is the fix for
            # "it dumped my instruction into the body" — we now UNDERSTAND
            # the brief and write a proper subject + body.
            subject, body = self._draft_from_brief(to, brief)

        # Try the KIAN Chrome profile (via Playwright/CDP) first so the
        # compose opens in the same place the owner is logged in. If that's
        # not running, fall back to default Chrome via `open` so we don't
        # block him from getting a draft at all.
        url = _compose_url(to, subject, body)
        opened = False
        try:
            from tools.playwright_chrome import cdp_available, chrome_session
            if cdp_available():
                with chrome_session() as browser:
                    contexts = browser.contexts
                    if contexts:
                        page = contexts[0].new_page()
                        page.goto(url, wait_until="domcontentloaded", timeout=15000)
                        opened = True
        except Exception as e:
            log.info("CDP compose path failed (%s); falling back to chrome_apple", e)

        if not opened:
            opened = chrome_apple.open_url(url)

        if not opened:
            return AgentResult(direct_answer=(
                "Couldn't open Gmail in Chrome. Make sure Chrome is installed, "
                "or run: bash scripts/launch_chrome_debug.sh "
                "(opens the KIAN profile that email_draft prefers)."
            ))

        return AgentResult(
            direct_answer=(
                f"Compose window open in Chrome:\n"
                f"  To: {to}\n"
                f"  Subject: {subject or '(none)'}\n"
                f"  Body: {len(body)} char(s)\n\n"
                "I left it for you to review and send."
            ),
            facts=[f"Drafted email to {to} about {subject!r}"],
        )
