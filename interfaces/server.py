from __future__ import annotations

import json
import logging
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, UploadFile, File, Form
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from orchestrator.core import Orchestrator, load_config
from orchestrator.events import BusLogHandler, bus

log = logging.getLogger("kian.server")

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"
UPLOAD_DIR = ROOT / "data" / "uploads"
LOGS_DIR = ROOT / "logs"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def _configure_logging(level: str = "INFO") -> None:
    """File log (logs/kian.log) + live bus feed for the dashboard."""
    LOGS_DIR.mkdir(exist_ok=True)
    lvl = getattr(logging, level.upper(), logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(name)s [%(levelname)s] %(message)s")

    file_handler = logging.FileHandler(LOGS_DIR / "kian.log")
    file_handler.setLevel(lvl)
    file_handler.setFormatter(fmt)

    bus_handler = BusLogHandler()
    bus_handler.setLevel(logging.INFO)
    bus_handler.addFilter(lambda r: r.name.startswith("kian"))

    stderr = logging.StreamHandler(sys.stderr)
    stderr.setLevel(logging.WARNING)
    stderr.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.handlers[:] = [file_handler, bus_handler, stderr]
    for noisy in ("httpx", "httpcore", "urllib3", "sentence_transformers",
                  "transformers", "filelock", "huggingface_hub"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


cfg = load_config()
_configure_logging(cfg["logging"]["level"])
orch = Orchestrator(cfg)
DB_FILE = ROOT / cfg["paths"]["db_file"].lstrip("./")
START_TS = time.time()
bus.emit("system", "KIAN server started", session=orch.session_id)


def _notify_offline(reason: str = "stopped") -> None:
    """Say goodbye on Telegram when KIAN shuts down cleanly. (A hard crash
    can't do this — that's what tools/watchdog.py is for.)"""
    try:
        from tools import connectors
        if connectors.status().get("telegram", {}).get("configured"):
            connectors.telegram_send(f"🔴 KIAN is going offline ({reason}).")
    except Exception:
        pass


import atexit as _atexit
import signal as _signal
_atexit.register(_notify_offline)
for _sig in (_signal.SIGTERM, _signal.SIGINT):
    try:
        _signal.signal(_sig, lambda s, f: (_notify_offline("shutdown"), sys.exit(0)))
    except Exception:
        pass

# Start the two-way Telegram bridge if connected (chat with KIAN from your phone).
try:
    from tools import telegram_bot, connectors as _conn
    if _conn.status().get("telegram", {}).get("configured"):
        # started after safe_handle is defined below via a one-shot timer
        def _start_tg():
            telegram_bot.start(safe_handle)
        _threading_start = __import__("threading").Timer(1.0, _start_tg)
        _threading_start.daemon = True
        _threading_start.start()
        log.info("Telegram bridge scheduled")
except Exception as e:
    log.warning("telegram bridge not started: %s", e)

app = FastAPI(title="KIAN", version="2.0")

# Allow the KIAN Chrome extension (and local tools) to call the API.
from fastapi.middleware.cors import CORSMiddleware
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)

# ── One-line descriptions for every agent (what each one is for) ────────────
AGENT_INFO = {
    "research": ("Search", "Quick internet scrape for a fast answer.", "🔎"),
    "deep_research": ("Research", "Multi-round deep investigation + written report.", "🧠"),
    "finance": ("Finance", "Market data, tickers and money questions.", "💹"),
    "projects": ("Projects", "Tracks and reasons about your ongoing projects.", "📁"),
    "social": ("Social", "Drafts posts and social content in your voice.", "📣"),
    "actions": ("Actions", "Opens URLs, apps and sites — the do-it-now agent.", "⚡"),
    "scheduler": ("Scheduler", "Creates & manages recurring daily tasks (launchd).", "⏰"),
    "forms": ("Forms", "Auto-fills job applications with your resume (never submits).", "📝"),
    "jobs": ("Jobs", "Searches openings via JobSpy + ATS boards.", "💼"),
    "calendar": ("Calendar", "Reads upcoming events from macOS Calendar.", "📅"),
    "journal": ("Journal", "Daily reflections stored as long-term memory.", "📔"),
    "health": ("Health", "Structured health logging with a real schema.", "❤️"),
    "code_reviewer": ("Code Reviewer", "Reads a git diff and flags issues.", "🔬"),
    "email_draft": ("Email Draft", "Composes Gmail drafts via Chrome.", "✉️"),
    "self_repair": ("Self-Repair", "Runs pytest and proposes fixes for failures.", "🛠️"),
    "screen": ("Screen Reader", "Reads what's on your screen (OCR) and answers about it.", "👁️"),
}


# ── Chat / core ─────────────────────────────────────────────────────────────
class Ask(BaseModel):
    text: str
    speak: bool = False


class SetModel(BaseModel):
    model: str


@app.get("/health")
def health():
    return {"ok": True, "ollama": orch.llm.ping()}


@app.post("/api/quit")
def api_quit():
    """Kill switch — stops KIAN AND unloads the auto-restart service so it stays
    down (works whether launched via launchd or run.sh)."""
    _notify_offline("you quit it from the app")

    def _shutdown():
        time.sleep(0.6)  # let the HTTP response flush first
        la = Path.home() / "Library" / "LaunchAgents"
        for name in ("com.kian.watchdog", "com.kian.server"):
            p = la / f"{name}.plist"
            if p.exists():
                subprocess.run(["launchctl", "unload", str(p)], capture_output=True)
        os._exit(0)

    _threading.Thread(target=_shutdown, daemon=True).start()
    return {"ok": True, "message": "KIAN is shutting down. Reopen with ./run.sh or KIAN.command."}


import threading as _threading
_handle_lock = _threading.Lock()


def safe_handle(text: str) -> dict:
    """Serialize KIAN turns across the web + Telegram so they don't collide."""
    with _handle_lock:
        return orch.handle(text)


@app.post("/ask")
def ask(payload: Ask):
    result = safe_handle(payload.text)
    if payload.speak:
        try:
            from tools.voice import speak
            speak(result.get("answer", ""), blocking=False)
        except Exception:
            pass
    return result


@app.get("/models")
def models():
    try:
        avail = orch.llm.list_models()
    except Exception:
        avail = []
    return {"models": avail, "current": orch.planner.model}


@app.post("/set_model")
def set_model(payload: SetModel):
    orch.planner.model = payload.model
    log.info("planner model set to %s", payload.model)
    return {"ok": True, "current": orch.planner.model}


@app.post("/upload")
async def upload(file: UploadFile = File(...), prompt: str = Form("")):
    """Save an uploaded file and act on it. If the user typed a message
    alongside the file, THAT is the instruction (e.g. "tailor my resume to
    this JD"); otherwise fall back to a sensible per-type default."""
    dest = UPLOAD_DIR / file.filename
    data = await file.read()
    dest.write_bytes(data)
    ext = dest.suffix.lower()
    user_msg = (prompt or "").strip()

    # Resume import only when there's no explicit instruction — otherwise the
    # user's message wins (they may want us to *use* the resume, not re-import).
    if not user_msg and ext == ".pdf" and "resume" in file.filename.lower():
        try:
            from tools.resume_pdf import import_pdf_to_json
            parsed = import_pdf_to_json(dest)
            return {"route": "upload",
                    "answer": f"Imported resume: {parsed.get('full_name')} — "
                              f"{parsed.get('email')}. Saved to data/resume.json."}
        except Exception as e:
            return {"route": "error", "answer": f"Couldn't parse resume: {e}"}

    # Images → OCR the text in them (job postings, docs, screenshots).
    if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
        from tools.screen import ocr_image
        r = ocr_image(str(dest))
        if r.get("ok") and r.get("text", "").strip():
            msg = user_msg or "Read this image and tell me what it says."
            result = orch.answer_document(msg, r["text"], filename=file.filename)
            result["uploaded"] = str(dest)
            return result
        return {"route": "upload", "uploaded": str(dest),
                "answer": (f"Scanned **{file.filename}** — no readable text found. I can read "
                           f"TEXT in images (screenshots, docs, job posts); describing photos of "
                           f"scenes/objects needs a vision model this Mac can't run.")}
    if ext in (".mp4", ".mov"):
        return {"route": "upload", "uploaded": str(dest),
                "answer": (f"Saved your video **{file.filename}**. Video understanding needs more "
                           f"than this Mac can run locally — but I can transcribe its audio if you "
                           f"add Whisper (a ~150MB download). Want that?")}

    content = _extract_text(dest, ext)
    if user_msg and _is_email_intent(user_msg):
        # "email/send this to …" with the file as the attachment → compose flow.
        result = orch.compose_email(user_msg, attachment_path=str(dest))
    elif content:
        # Reason over the document deterministically (won't mis-route an
        # attached resume into the job-apply pipeline).
        msg = user_msg or "Summarize this file and tell me what it is."
        result = orch.answer_document(msg, content, filename=file.filename)
    elif user_msg:
        result = orch.handle(f"{user_msg}\n\n(a file was attached at {dest})")
    else:
        result = orch.handle(f"I uploaded a file at {dest}. What can you tell me about it?")
    result["uploaded"] = str(dest)
    return result


def _is_email_intent(msg: str) -> bool:
    t = (msg or "").lower()
    if "gmail" in t:
        return True
    has_mail = "mail" in t or "email" in t or "e-mail" in t
    verb = any(v in t for v in ("send", "write", "draft", "compose",
                                "prepare", "reply", "shoot", "fire off"))
    return has_mail and verb


def _extract_text(path: Path, ext: str) -> str:
    """Best-effort plain-text extraction from an uploaded file."""
    try:
        if ext in (".txt", ".csv", ".md", ".json"):
            return path.read_text(errors="replace")
        if ext == ".pdf":
            try:
                from pypdf import PdfReader
            except Exception:
                try:
                    from PyPDF2 import PdfReader  # type: ignore
                except Exception:
                    return ""
            reader = PdfReader(str(path))
            return "\n".join((p.extract_text() or "") for p in reader.pages)
        if ext == ".docx":
            try:
                import docx  # python-docx
            except Exception:
                return ""
            return "\n".join(p.text for p in docx.Document(str(path)).paragraphs)
    except Exception as e:
        log.warning("text extract failed for %s: %s", path.name, e)
    return ""


# ── Dashboard API ───────────────────────────────────────────────────────────
def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_FILE))
    conn.row_factory = sqlite3.Row
    return conn


@app.get("/api/status")
def api_status():
    """Everything the header + overview needs in one call."""
    try:
        online = orch.llm.ping()
    except Exception:
        online = False
    return {
        "ollama": online,
        "model": orch.planner.model,
        "session": orch.session_id,
        "lang_pref": orch.lang_pref,
        "uptime_seconds": int(time.time() - START_TS),
        "agents_enabled": len(orch.agents),
        "current": bus.current_work(),
        "latest_event_id": bus.latest_id(),
    }


class ClearReq(BaseModel):
    all: bool = False


@app.post("/api/new_chat")
def api_new_chat(payload: ClearReq = ClearReq()):
    """Clear the conversation (this session, or everything with all=true).
    Long-term facts are kept."""
    return orch.new_conversation(wipe_all=payload.all)


@app.get("/api/conversations")
def api_conversations():
    """Past conversations, newest first, to reopen and continue."""
    try:
        return {"conversations": orch.memory.list_sessions(),
                "current": orch.session_id}
    except Exception as e:
        return {"conversations": [], "error": str(e)}


class ResumeReq(BaseModel):
    session_id: str


@app.post("/api/conversations/resume")
def api_resume(payload: ResumeReq):
    """Reopen a past conversation and continue from where it left off."""
    return orch.resume_session(payload.session_id)


# ── Chrome extension: profile for form autofill + activity reporting ────────
@app.get("/api/profile")
def api_profile():
    """Structured applicant data the extension uses to fill job forms.
    Never includes secrets (no passwords)."""
    prof = {}
    kj = KIANJOBS_DIR / "config.json"
    if kj.exists():
        try:
            d = json.loads(kj.read_text())
            for k in ("first_name", "last_name", "phone", "city", "state", "zip",
                      "linkedin", "github", "portfolio", "work_auth",
                      "requires_sponsorship"):
                if d.get(k):
                    prof[k] = d[k]
            prof["email"] = d.get("application_email") or d.get("personal_email", "")
        except Exception:
            pass
    rj = ROOT / "data" / "resume.json"
    if rj.exists():
        try:
            r = json.loads(rj.read_text())
            prof.setdefault("first_name", (r.get("full_name", "").split(" ") or [""])[0])
            prof.setdefault("email", r.get("email", ""))
            prof.setdefault("phone", r.get("phone", ""))
        except Exception:
            pass
    prof["full_name"] = f"{prof.get('first_name','')} {prof.get('last_name','')}".strip()
    return prof


class ExtEvent(BaseModel):
    action: str
    detail: str = ""


@app.post("/api/ext/event")
def api_ext_event(e: ExtEvent):
    """The extension reports what it's doing → shows live in the dashboard,
    so it appears as an active agent."""
    bus.emit("agent", f"[chrome] {e.action}: {e.detail}"[:140],
             phase="done", agent="chrome-ext")
    return {"ok": True}


# ── App connectors ──────────────────────────────────────────────────────────
@app.get("/api/connections")
def api_connections():
    from tools import connectors
    return connectors.status()


class GmailConn(BaseModel):
    address: str
    app_password: str


@app.post("/api/connections/gmail")
def api_connections_gmail(p: GmailConn):
    """Save + immediately try to log in, so we report the REAL Gmail response
    instead of guessing from the password length."""
    from tools import connectors
    connectors.save("gmail", {"address": p.address.strip(),
                              "app_password": p.app_password.replace(" ", "")})
    # Verify by opening an SMTP session (no email sent).
    login = connectors.gmail_login_check()
    if login.get("ok"):
        return {"ok": True, "verified": True, **connectors.status()}
    return {"ok": False, "error": login.get("error"), **connectors.status()}


@app.post("/api/connections/gmail/test")
def api_connections_gmail_test():
    """Send a test email to yourself to confirm the connector works."""
    from tools import connectors
    g = connectors.load().get("gmail", {})
    addr = g.get("address")
    if not addr:
        return {"ok": False, "error": "Add your Gmail first."}
    return connectors.gmail_send(addr, "KIAN connector test ✅",
                                 "This is KIAN confirming your Gmail connector works. "
                                 "You can now send real emails from KIAN.")


class TgConn(BaseModel):
    token: str
    chat_id: str = ""


@app.post("/api/connections/telegram")
def api_connections_telegram(p: TgConn):
    from tools import connectors
    return connectors.telegram_connect(p.token, p.chat_id)


@app.post("/api/connections/telegram/test")
def api_connections_telegram_test():
    from tools import connectors
    return connectors.telegram_send("✅ KIAN connected. I'll message you here.")


@app.get("/api/stats")
def api_stats():
    stats = {"messages": 0, "facts": 0, "health_logs": 0,
             "user_msgs": 0, "assistant_msgs": 0, "routes": {}, "jobs": {}}
    try:
        with _db() as c:
            stats["messages"] = c.execute("select count(*) from messages").fetchone()[0]
            stats["facts"] = c.execute("select count(*) from facts").fetchone()[0]
            stats["health_logs"] = c.execute("select count(*) from health_log").fetchone()[0]
            stats["user_msgs"] = c.execute(
                "select count(*) from messages where role='user'").fetchone()[0]
            stats["assistant_msgs"] = c.execute(
                "select count(*) from messages where role='assistant'").fetchone()[0]
            for row in c.execute(
                    "select meta from messages where role='assistant' and meta is not null"):
                try:
                    r = json.loads(row[0]).get("route")
                    if r:
                        stats["routes"][r] = stats["routes"].get(r, 0) + 1
                except Exception:
                    pass
    except Exception as e:
        log.warning("stats db error: %s", e)
    try:
        from tools.job_tracker import count_by_status, TRACKER_FILE
        if Path(TRACKER_FILE).exists():
            stats["jobs"] = count_by_status()
    except Exception:
        pass
    return stats


@app.get("/api/agents")
def api_agents():
    """List every agent, whether it's enabled/loaded, and how often it's run."""
    route_counts: dict = {}
    try:
        with _db() as c:
            for row in c.execute(
                    "select meta from messages where role='assistant' and meta is not null"):
                try:
                    r = json.loads(row[0]).get("route")
                    if r:
                        route_counts[r] = route_counts.get(r, 0) + 1
                except Exception:
                    pass
    except Exception:
        pass
    out = []
    for key, (title, desc, icon) in AGENT_INFO.items():
        loaded = key in orch.agents
        out.append({
            "key": key, "title": title, "description": desc, "icon": icon,
            "enabled": loaded, "runs": route_counts.get(key, 0),
        })
    out.sort(key=lambda a: (-a["runs"], a["title"]))
    return {"agents": out}


@app.get("/api/activity")
def api_activity(since: int = 0):
    """Live event feed — poll with the last id you saw."""
    return {"events": bus.snapshot(since=since), "latest": bus.latest_id()}


@app.get("/api/logs")
def api_logs(file: str = "kian.log", lines: int = 200):
    """Tail a log file. Restricted to logs/ for safety."""
    safe = Path(file).name  # strip any path components
    target = LOGS_DIR / safe
    if not target.exists() or not str(target.resolve()).startswith(str(LOGS_DIR.resolve())):
        return {"file": safe, "lines": [], "error": "not found"}
    try:
        content = target.read_text(errors="replace").splitlines()
    except Exception as e:
        return {"file": safe, "lines": [], "error": str(e)}
    available = sorted(p.name for p in LOGS_DIR.glob("*.log"))
    return {"file": safe, "lines": content[-lines:], "available": available,
            "total": len(content)}


class LogClear(BaseModel):
    file: str = "kian.log"


@app.post("/api/logs/clear")
def api_logs_clear(p: LogClear):
    safe = Path(p.file).name
    target = LOGS_DIR / safe
    if target.exists() and str(target.resolve()).startswith(str(LOGS_DIR.resolve())):
        target.write_text("")
        return {"ok": True}
    return {"ok": False, "error": "not found"}


@app.post("/api/facts/clear")
def api_facts_clear():
    try:
        with _db() as c:
            n = c.execute("DELETE FROM facts").rowcount
        return {"ok": True, "cleared": n}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/api/messages")
def api_messages(limit: int = 40):
    out = []
    try:
        with _db() as c:
            rows = c.execute(
                "select ts, role, content, meta from messages order by id desc limit ?",
                (limit,)).fetchall()
        for r in reversed(rows):
            meta = {}
            try:
                meta = json.loads(r["meta"]) if r["meta"] else {}
            except Exception:
                pass
            out.append({"ts": r["ts"], "role": r["role"], "content": r["content"],
                        "route": meta.get("route")})
    except Exception as e:
        log.warning("messages db error: %s", e)
    return {"messages": out}


@app.get("/api/facts")
def api_facts(limit: int = 60):
    out = []
    try:
        with _db() as c:
            rows = c.execute(
                "select ts, kind, text from facts order by id desc limit ?",
                (limit,)).fetchall()
        out = [{"ts": r["ts"], "kind": r["kind"], "text": r["text"]} for r in rows]
    except Exception as e:
        log.warning("facts db error: %s", e)
    return {"facts": out}


# ── Scheduled / daily tasks ─────────────────────────────────────────────────
class NewTask(BaseModel):
    text: str  # natural language e.g. "every weekday at 9am run daily smoke"


@app.get("/api/tasks")
def api_tasks():
    try:
        from tools.scheduler import list_schedules, describe_schedule
        tasks = list_schedules()
        for t in tasks:
            try:
                sched = {"kind": None}
                if t.get("calendar"):
                    t["when"] = _describe_calendar(t["calendar"])
                elif t.get("interval_seconds"):
                    t["when"] = f"every {t['interval_seconds'] // 60} min"
                else:
                    t["when"] = "—"
            except Exception:
                t["when"] = "—"
        return {"tasks": tasks}
    except Exception as e:
        return {"tasks": [], "error": str(e)}


def _describe_calendar(cal) -> str:
    cals = cal if isinstance(cal, list) else [cal]
    days = {0: "Sun", 1: "Mon", 2: "Tue", 3: "Wed", 4: "Thu", 5: "Fri", 6: "Sat"}
    parts = []
    for c in cals:
        h = c.get("Hour", 0)
        m = c.get("Minute", 0)
        wd = c.get("Weekday")
        t = f"{h:02d}:{m:02d}"
        parts.append(f"{days.get(wd, '')} {t}".strip() if wd is not None else f"daily {t}")
    return ", ".join(parts)


@app.post("/api/tasks")
def api_create_task(payload: NewTask):
    try:
        from tools.scheduler import (
            extract_schedule_and_prompt, create_schedule,
            label_from_prompt, list_schedules,
        )
        sched, prompt = extract_schedule_and_prompt(payload.text)
        if not sched:
            return {"ok": False, "error": "Couldn't parse a schedule from that."}
        taken = {t["label"] for t in list_schedules()}
        label = label_from_prompt(prompt or payload.text, taken)
        create_schedule(label, prompt or payload.text, sched)
        bus.emit("system", f"Scheduled task '{label}' created")
        return {"ok": True, "label": label}
    except Exception as e:
        log.exception("create task failed")
        return {"ok": False, "error": str(e)}


@app.delete("/api/tasks/{label}")
def api_delete_task(label: str):
    try:
        from tools.scheduler import remove_schedule
        ok = remove_schedule(label)
        if ok:
            bus.emit("system", f"Scheduled task '{label}' removed")
        return {"ok": ok}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ── Autopilot (autonomous job loop) ─────────────────────────────────────────
from orchestrator.autopilot import Autopilot, load_config as ap_load_config, save_config as ap_save_config

autopilot = Autopilot(orch)


@app.post("/api/autopilot/run")
def api_autopilot_run():
    """Run one autonomous cycle now (also what the scheduled task calls)."""
    try:
        return {"ok": True, **autopilot.run_cycle()}
    except Exception as e:
        log.exception("autopilot run failed")
        return {"ok": False, "error": str(e)}


@app.get("/api/autopilot/queue")
def api_autopilot_queue(status: str = ""):
    from tools import tracker
    return {"jobs": tracker.list_jobs(status or None, limit=200),
            "counts": tracker.counts()}


class StatusReq(BaseModel):
    url: str
    status: str
    notes: str = ""


@app.post("/api/autopilot/status")
def api_autopilot_status(p: StatusReq):
    from tools import tracker
    ok = tracker.set_status(p.url, p.status, p.notes or None)
    return {"ok": ok}


@app.get("/api/autopilot/config")
def api_autopilot_config():
    return ap_load_config()


class ApCfg(BaseModel):
    roles: list[str] | None = None
    locations: list[str] | None = None
    per_role: int | None = None


@app.post("/api/autopilot/config")
def api_autopilot_config_set(p: ApCfg):
    cfg = {k: v for k, v in p.dict().items() if v is not None}
    return ap_save_config(cfg)


@app.get("/api/jobs")
def api_jobs(limit: int = 25):
    try:
        from tools.job_tracker import get_pending, count_by_status, TRACKER_FILE
        if not Path(TRACKER_FILE).exists():
            return {"pending": [], "counts": {}}
        return {"pending": get_pending(limit=limit), "counts": count_by_status()}
    except Exception as e:
        return {"pending": [], "counts": {}, "error": str(e)}


# ── kian-jobs deep-dive dashboard (embedded in the Jobs tab) ─────────────────
import socket
import subprocess

KIANJOBS_DIR = Path(os.environ.get("KIANJOBS_DIR", str(Path.home() / "kian-jobs")))
KIANJOBS_PORT = int(os.environ.get("KIANJOBS_PORT", "5001"))
_kianjobs_proc: Optional[subprocess.Popen] = None


def _port_open(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex((host, port)) == 0


@app.get("/api/chrome/status")
def api_chrome_status():
    """Is the dedicated KIAN Chrome (CDP :9222) up? Needed for email attach +
    job apply automation."""
    try:
        from tools.playwright_chrome import cdp_available
        return {"up": cdp_available()}
    except Exception as e:
        return {"up": False, "error": str(e)}


@app.post("/api/chrome/launch")
def api_chrome_launch():
    """Launch the KIAN Chrome profile with CDP (so you don't touch the terminal).
    Log into Gmail/LinkedIn once in that window; it persists."""
    try:
        from tools.playwright_chrome import cdp_available
        if cdp_available():
            return {"ok": True, "already": True}
        script = ROOT / "scripts" / "launch_chrome_debug.sh"
        if not script.exists():
            return {"ok": False, "error": "launch_chrome_debug.sh missing"}
        subprocess.Popen(["bash", str(script)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(30):
            if cdp_available():
                bus.emit("system", "KIAN Chrome launched (CDP :9222)")
                return {"ok": True}
            time.sleep(0.5)
        return {"ok": False, "error": "Chrome started but CDP didn't come up in time"}
    except Exception as e:
        log.exception("chrome launch failed")
        return {"ok": False, "error": str(e)}


@app.get("/api/jobs/dashboard/status")
def api_jobs_dash_status():
    up = _port_open(KIANJOBS_PORT)
    return {
        "up": up,
        "url": f"http://127.0.0.1:{KIANJOBS_PORT}/",
        "installed": (KIANJOBS_DIR / "dashboard.py").exists(),
        "dir": str(KIANJOBS_DIR),
    }


@app.post("/api/jobs/dashboard/start")
def api_jobs_dash_start():
    """Launch the kian-jobs Flask dashboard (its own venv) as a managed
    subprocess, if it isn't already listening."""
    global _kianjobs_proc
    if _port_open(KIANJOBS_PORT):
        return {"ok": True, "already": True, "url": f"http://127.0.0.1:{KIANJOBS_PORT}/"}
    dash = KIANJOBS_DIR / "dashboard.py"
    if not dash.exists():
        return {"ok": False, "error": f"kian-jobs not found at {KIANJOBS_DIR}"}
    py = KIANJOBS_DIR / "venv" / "bin" / "python"
    py = str(py) if py.exists() else sys.executable
    try:
        logf = open(LOGS_DIR / "kianjobs_dashboard.log", "ab")
        _kianjobs_proc = subprocess.Popen(
            [py, str(dash)], cwd=str(KIANJOBS_DIR),
            stdout=logf, stderr=logf,
        )
        bus.emit("system", "kian-jobs dashboard launching…")
        # Give it a few seconds for a fast bind; otherwise return "starting"
        # and let the UI poll /status (cold import pulls in pandas/selenium and
        # can take ~15s).
        for _ in range(8):
            if _port_open(KIANJOBS_PORT):
                bus.emit("system", "kian-jobs dashboard online")
                return {"ok": True, "url": f"http://127.0.0.1:{KIANJOBS_PORT}/"}
            time.sleep(0.5)
        return {"ok": True, "starting": True, "url": f"http://127.0.0.1:{KIANJOBS_PORT}/"}
    except Exception as e:
        log.exception("failed to start kian-jobs dashboard")
        return {"ok": False, "error": str(e)}


# ── Static / index ──────────────────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
def index():
    page = STATIC_DIR / "dashboard.html"
    if page.exists():
        return page.read_text()
    legacy = STATIC_DIR / "index.html"
    if legacy.exists():
        return legacy.read_text()
    return "<h1>KIAN</h1><p>static/dashboard.html missing</p>"


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def run() -> None:
    import uvicorn
    host = os.environ.get("KIAN_HOST", cfg["server"]["host"])
    port = int(os.environ.get("KIAN_PORT", cfg["server"]["port"]))
    log.info("KIAN listening on http://%s:%s", host, port)
    uvicorn.run(app, host=host, port=port, log_level=cfg["logging"]["level"].lower())


if __name__ == "__main__":
    run()
