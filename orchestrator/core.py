from __future__ import annotations

import logging
import re
import uuid
from pathlib import Path
from typing import Optional

import yaml

from agents.base import AgentResult
from memory.store import Memory

from .events import bus
from .llm import OllamaClient
from .planner import Planner
from .router import Router

log = logging.getLogger("kian.orchestrator")


def load_config(path: Optional[str] = None) -> dict:
    """Load config.yaml. If `path` is None, find it next to the project root
    regardless of the current working directory."""
    if path is None:
        # orchestrator/core.py → ../config.yaml
        path = str(Path(__file__).resolve().parent.parent / "config.yaml")
    with open(path, "r") as f:
        return yaml.safe_load(f)


class Orchestrator:
    def __init__(self, config: dict):
        self.config = config
        self.llm = OllamaClient(
            host=config["ollama"]["host"],
            timeout=config["ollama"]["timeout_seconds"],
        )
        self.router = Router(
            self.llm,
            model=config["models"]["router"],
            temperature=config["ollama"]["router_temperature"],
        )
        self.planner = Planner(
            self.llm,
            model=config["models"]["planner"],
            temperature=config["ollama"]["planner_temperature"],
            num_ctx=config["ollama"]["num_ctx"],
            telugu_model=config["models"].get("planner_telugu"),
            telugu_keep_alive=config["ollama"].get("telugu_keep_alive", "0s"),
        )
        self._embedder_name = config["models"]["embedder"]
        # Fresh session per Orchestrator instance — prevents cross-session
        # context contamination in recent(). Long-term facts still recall
        # across sessions via memory.recall().
        self.session_id = uuid.uuid4().hex[:12]
        log.info("session_id=%s", self.session_id)
        self.memory = Memory(
            config["paths"]["db_file"],
            embedder_factory=self._make_embedder,
            session_id=self.session_id,
        )
        self.agents = self._load_agents(config["agents"]["enabled"])
        # Session-sticky language preference. Updated by explicit directives
        # ("talk in telugu", "english letters") and by content detection.
        # Stays put across turns so the planner has an anchor.
        self.lang_pref: dict = {"lang": "en", "script": "native"}
        # A drafted email waiting on a recipient address (set when the user
        # asks to send but gives no To: — so a follow-up "to x@y.com" completes
        # it instead of KIAN inventing a recipient).
        self.pending_email: Optional[dict] = None

    def _update_lang_pref(self, user_text: str) -> None:
        """Update self.lang_pref based on the current turn.

        Rules:
        - Explicit directive (e.g. 'talk in english', 'use english letters')
          always wins.
        - Otherwise, if detection says Telugu, switch to Telugu — but DON'T
          auto-switch back to English on detection (a one-word "ok" shouldn't
          undo a Telugu conversation).
        """
        from tools.lang import detect_language, detect_language_directive
        directive = detect_language_directive(user_text)
        if directive["lang"]:
            self.lang_pref["lang"] = directive["lang"]
        else:
            detected = detect_language(user_text)
            if detected == "te":
                self.lang_pref["lang"] = "te"
        if directive["script"]:
            self.lang_pref["script"] = directive["script"]

    @staticmethod
    def _maybe_preroute(user_text: str) -> Optional[dict]:
        """Return a routing decision for unambiguous patterns, else None."""
        import re as _re
        from tools.scheduler import has_schedule_pattern
        t = user_text.lower()
        # Screen reading (OCR): "read my screen", "what's on my screen"
        if any(p in t for p in ("my screen", "the screen", "on screen",
                                "read screen", "read the screen")):
            return {"route": "screen", "confidence": 1.0, "reason": "screen read (OCR)"}
        # Build a website/webpage → projects (which actually generates one).
        # Must win over 'actions' (a URL in the text) and 'email' (stray words).
        if _re.search(r"\b(build|make|create|generate|design)\b.{0,25}"
                      r"\b(web\s?site|web\s?page|website|webpage|landing\s?page|site)\b", t):
            return {"route": "projects", "confidence": 1.0, "reason": "build-website intent"}
        # Scheduler patterns ("every weekday at 9am", "in 2 hours", etc.)
        if has_schedule_pattern(user_text):
            return {"route": "scheduler", "confidence": 1.0, "reason": "schedule time pattern"}
        # Scheduler management ("list my schedules", "delete schedule X", "delete all tasks")
        mgmt_keywords = (
            "list schedule", "list my schedule", "show schedule", "my schedule",
            "delete schedule", "remove schedule", "cancel schedule", "unschedule",
            "delete all schedule", "remove all schedule", "cancel all schedule",
            "delete all task", "remove all task", "cancel all task",
            "delete everything", "remove everything", "clear all", "wipe all",
        )
        if any(k in t for k in mgmt_keywords):
            return {"route": "scheduler", "confidence": 1.0, "reason": "schedule management"}
        # Jobs intent: "find/list <role> jobs/openings/positions"
        # Also catches: "deep dive on jobs", "job market", "look for openings",
        # "find me roles". These ALWAYS go to jobs (not research+actions, which
        # tends to hallucinate fake company URLs).
        t_lower = user_text.lower()
        if Orchestrator._wants_jobs(user_text):
            return {"route": "jobs", "confidence": 1.0, "reason": "job-search intent"}
        # "deep dive on job market" / "research jobs" — still jobs, NOT research.
        # But skip if it's a learning/advice question (guarded by _wants_jobs's
        # markers) so "how to crack jobs" doesn't scrape.
        _advice = any(m in t_lower for m in (
            "teach", "learn", "how to", "how do i", "how can i", "roadmap",
            "explain", "tips", "advice", "crack job", "keypoints", "key points"))
        if not _advice and ("job market" in t_lower or ("jobs" in t_lower and any(
            w in t_lower for w in ("deep dive", "deep drive", "research", "look up", "lookup", "find me", "show me")
        ))):
            return {"route": "jobs", "confidence": 1.0, "reason": "job-market query → jobs (not research)"}
        # Compound: "find/list X AND open in chrome" OR "find X AND apply with resume"
        # → route to research first; the chain at the end of handle() does the rest.
        if Orchestrator._has_research_intent(user_text) and (
            Orchestrator._wants_compound_open(user_text)
            or Orchestrator._wants_compound_apply(user_text)
        ):
            return {"route": "research", "confidence": 1.0, "reason": "compound: research → open/apply"}
        # Email intent: a recipient address + a mail verb. The 3B router often
        # mis-reads "send mail to X …" (missed the 'email' keyword) and dumped
        # the request into the body; this makes it deterministic.
        import re as _re
        if _re.search(r"[\w.%+-]+@[\w.-]+\.[a-z]{2,}", t_lower) and any(
            w in t_lower for w in ("email", "e-mail", " mail", "gmail", "compose", "draft an")
        ):
            return {"route": "email_draft", "confidence": 1.0, "reason": "recipient address + mail verb"}
        # Direct forms: a URL plus "fill"/"apply" verb
        if "http" in t_lower and any(w in t_lower for w in ("fill", "apply to", "apply at")):
            return {"route": "forms", "confidence": 1.0, "reason": "direct form fill"}
        # STRONG ACTIONS: any "open / launch / play / go to" command ALWAYS goes
        # to the actions agent — never to chat (which fakes it). This is the
        # real-time-do-it-now path. Covers URLs, site shortcuts, and Mac apps.
        if Orchestrator._wants_action(user_text):
            return {"route": "actions", "confidence": 1.0, "reason": "direct action command"}
        return None

    @staticmethod
    def _wants_action(text: str) -> bool:
        """True iff this is an imperative 'do it now' command for the actions agent."""
        # Strip leading quotes/punctuation so `'open my gmail'` still counts.
        t = text.lower().strip().strip("'\"“”‘’ ,.:;-")
        # Has a real URL → definitely an action
        if "http://" in t or "https://" in t:
            return True
        # Starts with an action verb
        action_verbs = ("open ", "launch ", "play ", "go to ", "navigate to ",
                         "visit ", "start ", "show me ")
        if t.startswith(action_verbs):
            # but NOT "open a project" / "show me jobs" (handled by other routes)
            if "project" in t or "job" in t:
                return False
            return True
        # "<site> in chrome/safari/browser"
        if any(p in t for p in (" in chrome", " in safari", " in browser",
                                 "open those", "open them", "open the link",
                                 "open these")):
            return True
        return False

    @staticmethod
    def _wants_jobs(text: str) -> bool:
        """True iff the message asks us to FIND/scrape job postings — not career
        advice, learning, or 'how to get a job' questions."""
        t = text.lower()
        # Learning / advice / how-to questions are NEVER a posting search, even
        # when they mention "jobs"/"roles". This is the fix for "teach me llms …
        # to crack jobs" misrouting to the scraper.
        advice_markers = (
            "teach me", "teach", "learn", "how do i", "how to", "how can i",
            "how should i", "what is", "what are", "explain", "roadmap",
            "guide me", "study", "prepare", "tips", "advice", "curriculum",
            "syllabus", "cut down", "crack job", "crack the job", "get a job",
            "get hired", "land a job", "interview", "keypoints", "key points",
        )
        if any(m in t for m in advice_markers):
            return False
        job_nouns = ("jobs", "job posting", "job postings", "openings",
                      "vacancies", "positions", "roles", "hiring",
                      "career posting", "career postings")
        if not any(n in t for n in job_nouns):
            return False
        search_verbs = ("find", "search", "list", "show me", "give me", "look up",
                         "lookup", "look for", "get me", "scrape", "fetch", "apply")
        if any(v in t for v in search_verbs):
            return True
        # Bare "<role> jobs in <location>" (no verb) still counts — but require a
        # location clause so a passing mention of "jobs" doesn't trigger a scrape.
        return bool(re.search(r"\b(jobs?|openings?|positions?|roles?|vacancies)\b", t)
                    and re.search(r"\bin\s+[a-z]", t))

    @staticmethod
    def _wants_compound_open(text: str) -> bool:
        """True iff the message contains an 'open these in browser' style action verb."""
        t = text.lower()
        phrases = (
            "open them in chrome", "open them in safari", "open them in browser",
            "open in chrome", "open in safari", "open in browser",
            "open every link", "open every result", "open all the links",
            "open all in", "open these in", "open all links",
            "in different tabs", "in different tab",
            "open the links", "open the urls", "open the results",
            "open each",
        )
        return any(p in t for p in phrases)

    @staticmethod
    def _wants_compound_apply(text: str) -> bool:
        """True iff the message asks to fill / apply with the resume."""
        t = text.lower()
        phrases = (
            "apply with my resume", "apply with resume", "apply using my resume",
            "fill the forms", "fill the applications", "fill all forms",
            "submit my application", "apply to all", "apply to these",
            "fill them out", "fill out these", "fill out the forms",
            "apply for all", "use my resume to apply",
        )
        return any(p in t for p in phrases)

    @staticmethod
    def _has_research_intent(text: str) -> bool:
        """Light heuristic: the message asks us to find/list/search/show something."""
        t = text.lower()
        signals = (
            "find", "search", "list", "show me", "give me", "research",
            "lookup", "look up", "postings", "openings", "vacancies",
            "jobs", "articles", "results", "positions", "papers",
            "news", "tutorials", "guides",
        )
        return any(s in t for s in signals)

    def _make_embedder(self):
        try:
            from sentence_transformers import SentenceTransformer
            log.info("loading embedder %s on CPU (keeps Apple GPU free for Ollama)", self._embedder_name)
            # device="cpu" is critical on 8 GB Macs — otherwise the embedder
            # eats MPS (Apple GPU) memory and Ollama's Metal kernels OOM with
            # kIOGPUCommandBufferCallbackErrorOutOfMemory. The model is tiny
            # (~120 MB) so CPU latency is negligible vs the LLM call.
            return SentenceTransformer(self._embedder_name, device="cpu")
        except Exception as e:
            log.warning("embedder unavailable (%s); recall disabled", e)
            return None

    def _load_agents(self, enabled: list[str]) -> dict:
        registry: dict = {}
        if "research" in enabled:
            from agents.research import ResearchAgent
            registry["research"] = ResearchAgent(self.llm, self.planner)
        if "deep_research" in enabled:
            from agents.deep_research import DeepResearchAgent
            registry["deep_research"] = DeepResearchAgent(self.llm, self.planner)
        if "finance" in enabled:
            from agents.finance import FinanceAgent
            registry["finance"] = FinanceAgent(self.llm, self.planner)
        if "projects" in enabled:
            from agents.projects import ProjectsAgent
            registry["projects"] = ProjectsAgent(self.llm, self.planner)
        if "social" in enabled:
            from agents.social import SocialAgent
            registry["social"] = SocialAgent(self.llm, self.planner)
        if "actions" in enabled:
            from agents.actions import ActionsAgent
            registry["actions"] = ActionsAgent(self.llm, self.planner)
        if "scheduler" in enabled:
            from agents.scheduler import SchedulerAgent
            registry["scheduler"] = SchedulerAgent(self.llm, self.planner)
        if "forms" in enabled:
            from agents.forms import FormsAgent
            registry["forms"] = FormsAgent(self.llm, self.planner)
        if "jobs" in enabled:
            from agents.jobs import JobsAgent
            registry["jobs"] = JobsAgent(self.llm, self.planner)
        if "calendar" in enabled:
            from agents.calendar import CalendarAgent
            registry["calendar"] = CalendarAgent(self.llm, self.planner)
        if "journal" in enabled:
            from agents.journal import JournalAgent
            registry["journal"] = JournalAgent(self.llm, self.planner)
        if "health" in enabled:
            from agents.health import HealthAgent
            registry["health"] = HealthAgent(self.llm, self.planner)
        if "code_reviewer" in enabled:
            from agents.code_reviewer import CodeReviewerAgent
            registry["code_reviewer"] = CodeReviewerAgent(self.llm, self.planner)
        if "email_draft" in enabled:
            from agents.email_draft import EmailDraftAgent
            registry["email_draft"] = EmailDraftAgent(self.llm, self.planner)
        if "self_repair" in enabled:
            from agents.self_repair import SelfRepairAgent
            registry["self_repair"] = SelfRepairAgent(self.llm, self.planner)
        if "screen" in enabled:
            from agents.screen import ScreenAgent
            registry["screen"] = ScreenAgent(self.llm, self.planner)
        return registry

    _EMAIL_RE = None

    @staticmethod
    def _find_email(text: str):
        import re as _re
        m = _re.search(r"[\w.%+-]+@[\w.-]+\.[a-z]{2,}", text or "", _re.IGNORECASE)
        return m.group(0) if m else None

    def _resume_attachment(self, text: str) -> Optional[str]:
        """When an email mentions attaching a resume but no file was uploaded,
        use the most recent resume on file."""
        t = (text or "").lower()
        if not any(w in t for w in ("resume", "cv", "attach")):
            return None
        root = Path(__file__).resolve().parent.parent / "data"
        up = root / "uploads"
        cands = [p for p in up.glob("*")
                 if p.suffix.lower() in (".pdf", ".docx", ".doc")] if up.exists() else []
        if cands:
            return str(max(cands, key=lambda p: p.stat().st_mtime))
        default = root / "the owner Resume.pdf"
        return str(default) if default.exists() else None

    def _recipient_from_recent(self):
        """Pull a likely recipient from the recent conversation (e.g. a recruiter
        address pasted a turn ago), skipping the owner's own addresses."""
        import re as _re
        try:
            msgs = self.memory.recent(n=16)
        except Exception:
            return None
        found = None
        for m in msgs:
            for addr in _re.findall(r"[\w.%+-]+@[\w.-]+\.[a-z]{2,}",
                                    m.get("content", ""), _re.IGNORECASE):
                if "owner" not in addr.lower():
                    found = addr  # keep last (most recent) non-owner address
        return found

    def _draft_professional_email(self, brief: str, attachment_name: str = "") -> tuple[str, str]:
        """Draft subject + body for a job-application-style email from a brief
        (which may include a pasted job description and a short note)."""
        att = (f"\nThe user is attaching '{attachment_name}' (their resume) — refer to it as "
               f"attached; do NOT paste its contents.") if attachment_name else ""
        prompt = (
            "Write a concise, professional email FOR the owner applying to / "
            "expressing interest in a role. 3-5 sentences, warm but businesslike. "
            "Do not include a greeting line or sign-off (added separately)." + att +
            "\nThe SUBJECT must be the ROLE (and company if known) only — e.g. "
            "'Application: Senior Data Analyst'. Do NOT put the owner's name in the subject.\n"
            f"\nContext / user's note (may include a job description):\n{brief[:3500]}\n\n"
            'Return STRICT JSON only: {"subject":"...","body":"..."}'
        )
        try:
            import json as _json, re as _re
            raw = self.planner.llm.generate(self.planner.model, prompt,
                                            temperature=0.4, num_ctx=4096).strip()
            m = _re.search(r"\{.*\}", raw, _re.DOTALL)
            obj = _json.loads(m.group(0) if m else raw)
            subject = str(obj.get("subject", "")).strip().strip('"')[:140]
            # Belt-and-suspenders: strip the name if the model still adds it.
            subject = _re.sub(r"\s*[-–—:]\s*owner(\s+)?\s*$", "",
                              subject, flags=_re.IGNORECASE).strip()
            core = str(obj.get("body", "")).strip().strip('"')
            if subject and core:
                return subject, f"Hi,\n\n{core}\n\nThanks,\nthe owner"
        except Exception as e:
            log.warning("pro-email draft failed: %s", e)
        return ("Application for the role",
                "Hi,\n\nI'm very interested in this role and have attached my resume "
                "for your review. I'd welcome the chance to discuss it — please feel "
                "free to call me back at your convenience.\n\nThanks,\nthe owner")

    def compose_email(self, instruction: str, attachment_path: Optional[str] = None) -> dict:
        """Draft a professional email and open a Gmail compose (KIAN Chrome) with
        the attachment. If no recipient is given, ASK — never invent one."""
        bus.emit("turn", "Email request", phase="start", text=instruction[:80])
        to = self._find_email(instruction) or self._recipient_from_recent()
        att_name = Path(attachment_path).name if attachment_path else ""
        subject, body = self._draft_professional_email(instruction, att_name)

        if not to:
            # Remember the draft so a follow-up "to x@y.com" finishes it.
            self.pending_email = {"subject": subject, "body": body,
                                  "attachment_path": attachment_path}
            bus.emit("turn", "Awaiting recipient", phase="done")
            preview = (f"I drafted this and {'attached ' + att_name if att_name else 'have it ready'} "
                       f"— I just need the recipient's email address.\n\n"
                       f"Subject: {subject}\n\n{body}\n\n"
                       f"**Who should I send it to?** (reply with their email)")
            return {"route": "email_draft", "answer": preview, "needs_recipient": True}

        # Gmail connected → SAVE A DRAFT (never auto-send). It lands in your
        # Gmail Drafts to review + send yourself; "send it" still sends if asked.
        try:
            from tools import connectors
            if connectors.status().get("gmail", {}).get("configured"):
                att = Path(attachment_path).name if attachment_path else ""
                self.pending_email = {"to": to, "subject": subject, "body": body,
                                      "attachment_path": attachment_path, "send_via": "gmail"}
                r = connectors.gmail_save_draft(to, subject, body, attachment_path)
                if r.get("ok"):
                    return {"route": "email_draft", "answer": (
                        f"📝 **Saved to your Gmail drafts** — to {to}"
                        f"{' with ' + att if att else ''}. Open Gmail → Drafts to review & send.\n\n"
                        f"Subject: {subject}\n\n{body}\n\n"
                        f"(Or say **send it** and I'll send it now instead.)")}
                return {"route": "email_draft", "answer": (
                    f"Drafted for {to} — couldn't auto-save to Gmail Drafts ({r.get('error')}).\n\n"
                    f"Subject: {subject}\n\n{body}\n\n"
                    f"Say **send it** to send it via Gmail.")}
        except Exception as e:
            log.warning("gmail draft failed: %s", e)
        return self._open_email(to, subject, body, attachment_path)

    def _open_email(self, to: str, subject: str, body: str,
                    attachment_path: Optional[str]) -> dict:
        from tools.gmail_compose import open_compose
        att_name = Path(attachment_path).name if attachment_path else ""
        bus.emit("agent", "opening Gmail compose…", phase="start", agent="email_draft")
        r = open_compose(to, subject, body, attachment_path=attachment_path)
        bus.emit("agent", "compose ready", phase="done", agent="email_draft")
        bus.emit("turn", "Request complete", phase="done", route="email_draft")
        if r.get("needs_setup") or r.get("needs_login"):
            # Keep the draft pending so a retry after setup completes it.
            self.pending_email = {"subject": subject, "body": body,
                                  "attachment_path": attachment_path, "to": to}
            return {"route": "email_draft", "answer": (
                f"Draft ready for **{to}** (Subject: {subject}).\n\n⚠️ {r.get('error')}\n\n"
                f"Once that's done, say **send it** and I'll open the compose with your "
                f"resume attached.")}
        att_note = (f" with **{att_name}** attached" if r.get("attached")
                    else (f" — but I couldn't auto-attach {att_name}; drag it in "
                          f"(it's at {attachment_path})" if att_name else ""))
        self.pending_email = None
        return {"route": "email_draft", "answer": (
            f"✅ Opened a Gmail compose to **{to}**{att_note}, ready for you to review "
            f"and Send (I never send it myself).\n\nSubject: {subject}")}

    # Only these EXACTLY mean "send" — nothing else sends (fixes 'Edit' sending).
    _SEND_WORDS = {
        "send it", "send", "send now", "send email", "send the email", "send now please",
        "go", "yes", "yes send it", "yes send", "yep", "yep send", "confirm",
        "ok send", "okay send", "send it now", "send please",
    }

    def _complete_pending_email(self, user_text: str) -> Optional[dict]:
        """A pending draft ONLY sends on an explicit confirmation. A new address
        while we're still waiting re-prepares the draft (but does NOT send).
        Anything else returns None so the turn routes normally (edit, new draft…)."""
        if not self.pending_email:
            return None
        pe = self.pending_email
        t = user_text.lower().strip().strip("'\"“”‘’ ,.!?")
        is_send = t in self._SEND_WORDS or t.startswith(("send it", "send now"))

        if is_send:
            to = pe.get("to") or self._find_email(user_text)
            if not to:
                return None
            self.memory.add_message("user", user_text)
            if pe.get("send_via") == "gmail":
                from tools import connectors
                att = pe.get("attachment_path")
                r = connectors.gmail_send(to, pe["subject"], pe["body"], att)
                self.pending_email = None
                answer = (f"✅ **Sent** to {to} via your Gmail"
                          f"{' with ' + Path(att).name if att else ''}. Done."
                          ) if r.get("ok") else f"Couldn't send: {r.get('error')}"
                self.memory.add_message("assistant", answer, meta={"route": "email_draft"})
                bus.emit("turn", "Request complete", phase="done", route="email_draft")
                return {"route": "email_draft", "answer": answer}
            return self._open_email(to, pe["subject"], pe["body"], pe.get("attachment_path"))

        # Still waiting for a recipient and they just gave one → re-prepare, DON'T send.
        new_addr = self._find_email(user_text)
        if not pe.get("to") and new_addr and len(t) < 100:
            pe["to"] = new_addr
            self.memory.add_message("user", user_text)
            att = pe.get("attachment_path")
            answer = (f"Ready to send to **{new_addr}**"
                      f"{' with ' + Path(att).name if att else ''}:\n\n"
                      f"Subject: {pe['subject']}\n\n{pe['body']}\n\n"
                      f"✅ Say **send it** to send. Nothing goes out until you do.")
            self.memory.add_message("assistant", answer, meta={"route": "email_draft"})
            return {"route": "email_draft", "answer": answer}

        # Not a completion (edit / new request / anything else) → route normally.
        return None

    def new_conversation(self, wipe_all: bool = False) -> dict:
        """Start a fresh chat: clear this session's messages and reset per-turn
        state. Long-term facts are preserved."""
        removed = self.memory.clear(all_sessions=wipe_all)
        self.session_id = uuid.uuid4().hex[:12]
        self.memory.session_id = self.session_id
        self.lang_pref = {"lang": "en", "script": "native"}
        self.pending_email = None
        bus.emit("system", f"New conversation started ({removed} msgs cleared)")
        return {"ok": True, "cleared": removed, "session": self.session_id}

    def resume_session(self, session_id: str) -> dict:
        """Switch the live context to a past conversation so the next turn
        continues from where it left off."""
        msgs = self.memory.session_messages(session_id)
        if not msgs:
            return {"ok": False, "error": "conversation not found"}
        self.session_id = session_id
        self.memory.session_id = session_id
        self.pending_email = None
        bus.emit("system", f"Resumed conversation {session_id[:8]} ({len(msgs)} msgs)")
        import json as _json
        out = []
        for m in msgs:
            meta = {}
            try:
                meta = _json.loads(m.get("meta") or "{}")
            except Exception:
                pass
            out.append({"role": m["role"], "content": m["content"],
                        "route": meta.get("route")})
        return {"ok": True, "session": session_id, "messages": out}

    def answer_document(self, user_msg: str, content: str, filename: str = "") -> dict:
        """Deterministic path for 'here's a document, do X with it'. Bypasses the
        intent router (which can dangerously mis-fire an attached resume into the
        job-apply pipeline) and reasons over the content directly."""
        bus.emit("turn", "Document request", phase="start", text=f"{user_msg} [{filename}]")
        self.memory.add_message("user", f"{user_msg} (attached: {filename})")
        if not self.llm.ping():
            bus.emit("turn", "Request failed", phase="done")
            return {"route": "document",
                    "answer": "Ollama isn't running. Start it with `ollama serve`."}
        self._update_lang_pref(user_msg)
        recent = self.memory.recent_with_bridge(n=self.config["memory"]["recent_window"])
        tool_context = (f"The user attached a file '{filename}'. Its content:\n"
                        f"\"\"\"\n{content[:6000]}\n\"\"\"")
        bus.emit("agent", "reading document…", phase="start", agent="document")
        answer = self.planner.answer(
            user_msg, recent=recent, recalled=[],
            tool_context=tool_context, lang_pref=dict(self.lang_pref),
        )
        bus.emit("agent", "document done", phase="done", agent="document")
        self.memory.add_message("assistant", answer, meta={"route": "document"})
        bus.emit("answer", "Answer ready", route="document")
        bus.emit("turn", "Request complete", phase="done", route="document")
        return {"route": "document", "answer": answer}

    def handle(self, user_text: str) -> dict:
        bus.emit("turn", "New request", phase="start", text=user_text)
        if not self.llm.ping():
            bus.emit("error", "Ollama offline", phase="done")
            bus.emit("turn", "Request failed", phase="done")
            return {
                "route": "error",
                "answer": "Ollama isn't running. Start it with: `ollama serve` (or open the Ollama app).",
            }

        # A drafted email is waiting on a recipient — complete it instead of
        # routing this turn as a fresh request.
        completed = self._complete_pending_email(user_text)
        if completed is not None:
            self.memory.add_message("assistant", completed["answer"],
                                    meta={"route": "email_draft"})
            return completed

        # Autopilot trigger (also what the scheduled launchd task runs).
        if user_text.strip().lower() in (
                "run autopilot", "autopilot", "run my autopilot",
                "run the autopilot", "hunt jobs", "autopilot run"):
            try:
                from .autopilot import Autopilot
                answer = Autopilot(self).digest()
                self.memory.add_message("assistant", answer, meta={"route": "autopilot"})
                bus.emit("turn", "Request complete", phase="done", route="autopilot")
                return {"route": "autopilot", "answer": answer}
            except Exception as e:
                log.exception("autopilot failed")
                return {"route": "autopilot", "answer": f"Autopilot failed: {e}"}

        self.memory.add_message("user", user_text)

        # ── Multi-step briefs → task planner (agents connected to each other).
        # A request like "scrape AI news and draft a linkedin post" is decomposed
        # into research→social and run as a chain, instead of one agent guessing.
        from .task_planner import is_multistep
        if is_multistep(user_text) and self._maybe_preroute(user_text) is None:
            try:
                from .task_planner import TaskPlanner
                result = TaskPlanner(self).run(user_text)
                self.memory.add_message("assistant", result["answer"],
                                        meta={"route": "task"})
                bus.emit("turn", "Request complete", phase="done", route="task")
                return result
            except Exception as e:
                log.exception("task planner failed; falling back to single route")
                bus.emit("error", f"task planner failed: {e}")

        # Update session-sticky language preference. Explicit directives win;
        # content detection only updates when Telugu is found (to avoid
        # accidentally flipping back to English on a one-word reply).
        self._update_lang_pref(user_text)

        # Pre-route shortcut: schedule patterns + scheduler-management phrases
        # bypass the 3B router. The 3B sometimes routes "tomorrow at 5pm,
        # tweet X" to social or "every 30 min, drink water" to chat. These
        # patterns are unambiguous; trust the regex.
        decision = self._maybe_preroute(user_text)
        if decision is None:
            decision = self.router.route(user_text)
        route = decision["route"]
        log.info("route=%s conf=%.2f reason=%s lang_pref=%s",
                 route, decision["confidence"], decision["reason"], self.lang_pref)
        bus.emit("route", f"Routed to {route}", route=route,
                 confidence=decision["confidence"], reason=decision["reason"])

        # Email intent (typed in chat) → unified compose flow: draft, find the
        # recipient (in-message or from recent context), attach the resume on
        # file, open the compose in KIAN Chrome. Never sends.
        if route == "email_draft":
            att = self._resume_attachment(user_text)
            result = self.compose_email(user_text, attachment_path=att)
            self.memory.add_message("assistant", result["answer"],
                                    meta={"route": "email_draft"})
            return result

        recent = self.memory.recent_with_bridge(n=self.config["memory"]["recent_window"])
        recalled = self.memory.recall(
            user_text,
            k=self.config["memory"]["recall_k"],
            min_score=self.config["memory"]["recall_min_score"],
        )

        tool_context: Optional[str] = None
        agent_urls: list[str] = []
        agent = self.agents.get(route)
        if agent:
            bus.emit("agent", f"{route} agent working…", phase="start", agent=route)
            try:
                result: AgentResult = agent.run(user_text, recent=recent, recalled=recalled)
                tool_context = result.tool_context
                agent_urls = list(result.urls)
                if result.facts:
                    for f in result.facts:
                        self.memory.add_fact(kind=route, text=f, meta={"source": route})
                bus.emit("agent", f"{route} agent done", phase="done", agent=route,
                         urls=len(agent_urls), facts=len(result.facts or []))
                if result.direct_answer:
                    self.memory.add_message("assistant", result.direct_answer, meta={"route": route})
                    bus.emit("answer", "Answer ready", route=route)
                    bus.emit("turn", "Request complete", phase="done", route=route)
                    return {"route": route, "answer": result.direct_answer, "decision": decision}
            except Exception as e:
                log.exception("agent %s failed", route)
                bus.emit("error", f"{route} agent failed: {e}", agent=route)
                tool_context = f"(agent {route} failed: {e})"

        answer = self.planner.answer(
            user_text,
            recent=recent,
            recalled=recalled,
            tool_context=tool_context,
            lang_pref=dict(self.lang_pref),
        )

        # If the agent surfaced URLs the planner didn't quote, append a Sources footer.
        # This makes URLs visible in the message text so the actions agent can act on them.
        if agent_urls:
            missing = [u for u in agent_urls if u not in answer]
            if missing:
                answer = answer.rstrip() + "\n\nSources:\n" + "\n".join(
                    f"- {u}" for u in missing[:5]
                )

        self.memory.add_message("assistant", answer, meta={"route": route})

        # ── Compound chains: research/jobs → actions, research/jobs → forms
        # If this turn surfaced URLs AND the user asked us to do something
        # with them, auto-chain. The follow-up agent reads the just-saved
        # assistant message (which has the URLs in the footer).
        followup = ""
        if agent_urls and route not in ("actions", "forms"):
            chain_agent_name: Optional[str] = None
            if self._wants_compound_apply(user_text) and "forms" in self.agents:
                chain_agent_name = "forms"
            elif self._wants_compound_open(user_text) and "actions" in self.agents:
                chain_agent_name = "actions"

            if chain_agent_name:
                try:
                    fresh_recent = self.memory.recent_with_bridge(n=self.config["memory"]["recent_window"])
                    ar = self.agents[chain_agent_name].run(
                        user_text, recent=fresh_recent, recalled=[]
                    )
                    if ar.direct_answer:
                        followup = "\n\n" + ("─" * 30) + "\n" + ar.direct_answer
                        self.memory.add_message(
                            "assistant", ar.direct_answer,
                            meta={"route": chain_agent_name, "chained_from": route},
                        )
                        route = f"{route}+{chain_agent_name}"
                except Exception as e:
                    log.exception("compound chain (%s) failed", chain_agent_name)
                    followup = f"\n\n(follow-up {chain_agent_name} failed: {e})"

        bus.emit("answer", "Answer ready", route=route)
        bus.emit("turn", "Request complete", phase="done", route=route)
        return {"route": route, "answer": answer + followup, "decision": decision}
