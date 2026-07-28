from __future__ import annotations

"""Forms agent — orchestrates the auto-apply pipeline.

Per URL:
  1. Detect domain (LinkedIn vs Greenhouse vs Workday vs …)
  2. Generate/find the tailored resume PDF for this job
  3. Launch debug Chrome with KIAN's profile (kills zombies if port 9222 is stuck)
  4. Attach Selenium safely
  5. Run tools/auto_apply.apply_to_url() which:
     - Tries the saved ATS playbook first (fast path)
     - Falls through to generic field fill across multiple steps
     - Stops at the Submit button — never auto-submits
  6. Show the owner the result, prompt 'Submit? [y/N]'
  7. If yes, click Submit. If no, leave tab open for him.
"""

import logging
import os
import re
import sys
import time
import signal
import subprocess
from pathlib import Path
from typing import Optional

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.common.exceptions import NoSuchWindowException, WebDriverException

from tools import screen_notify
from tools.applicant_info import build_info
from tools.auto_apply import (
    SUBMIT_HANDOFF_LABELS,
    apply_to_url,
    is_at_submit_step,
)
from tools.job_tracker import save_login, update_status
from tools.resume import ResumeError, find_resume, load_resume
from tools.resume_pdf_writer import write_pdf as write_tailored_pdf
from tools.resume_writer import write_resume as write_tailored_docx
from tools.simplify_copilot import (
    ensure_logged_in as simplify_ensure_logged_in,
    is_extension_installed as simplify_installed,
    trigger_autofill as simplify_autofill,
)
from tools.url_safety import is_safe as url_is_safe

from .base import Agent, AgentResult

log = logging.getLogger("kian.agents.forms")

_URL_RE = re.compile(r"https?://[^\s\)\]\<\>\"']+", re.IGNORECASE)
_MAX_FORMS_PER_TURN = 5
ENV_AUTO_SUBMIT = "KIAN_AUTO_SUBMIT"

DEFAULT_RESUME_PDF = Path.home() / "KIAN" / "data" / "the owner Resume.pdf"

# ============================================================================
# CORE FIX: Robust Browser Management
# ============================================================================
def get_robust_driver(port=9222):
    """Safely attaches to debug Chrome, killing zombie processes if needed."""
    # 1. Force kill any orphaned processes holding the port hostage
    try:
        pids = subprocess.check_output(f"lsof -t -i tcp:{port}", shell=True).decode().strip().split('\n')
        for pid in pids:
            if pid: 
                log.info(f"Killing zombie Chrome process {pid} on port {port}")
                os.kill(int(pid), signal.SIGKILL)
        time.sleep(1)
    except Exception:
        pass # Port is clear

    # 2. Attempt to Attach or Launch Fresh
    options = Options()
    options.add_experimental_option("debuggerAddress", f"127.0.0.1:{port}")
    
    try:
        driver = webdriver.Chrome(options=options)
        _ = driver.current_window_handle
        return driver
    except WebDriverException:
        log.warning("No active Chrome debug session found. Launching a fresh instance...")
        profile_path = "/Users/you/kian-jobs/chrome_profile"
        cmd = f"/Applications/Google\\ Chrome.app/Contents/MacOS/Google\\ Chrome --remote-debugging-port={port} --user-data-dir='{profile_path}'"
        subprocess.Popen(cmd, shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(3) # Give Chrome time to open the port
        return webdriver.Chrome(options=options)

# ============================================================================
# Helper Functions
# ============================================================================
def _stdin_is_interactive() -> bool:
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except Exception:
        return False

def _extract_urls(text: str) -> list[str]:
    urls = _URL_RE.findall(text or "")
    seen: set = set()
    out: list[str] = []
    for u in urls:
        u = u.rstrip(").,;:!?'\"")
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out

def _previous_assistant(recent: list[dict]) -> str | None:
    for m in reversed(recent):
        if m.get("role") == "assistant":
            return m.get("content", "")
    return None

def _ask_submit_permission(url: str, result: dict, driver=None, info=None, resume_path=None) -> bool:
    if os.environ.get(ENV_AUTO_SUBMIT, "").lower() in ("1", "true", "yes"):
        return True
    if not _stdin_is_interactive():
        return False
    while True:
        try:
            print(f"\n  ⮞ Review the open Chrome tab: {url}")
            print(f"    Fields filled: {result.get('fields_filled', 0)}")
            print(f"    Steps advanced: {result.get('steps_advanced', 0)}")
            print(f"    Used playbook: {result.get('used_playbook', False)}")
            print(f"    Final URL: {result.get('final_url', '')}")
            if result.get('fields_filled', 0) == 0:
                print("    ⚠️  0 fields filled — the form may not be open yet.")
                print("       Click 'Apply' in the Chrome tab, then type 'f' here to fill.")
            reply = input("    [y]=submit  [n]=skip  [f]=fill current page  > ").strip().lower()
            if reply in ("y", "yes"):
                return True
            if reply in ("f", "fill", "fillout", "fill out", "fillout the form"):
                if driver is not None and info is not None:
                    from tools.auto_apply import fill_visible_fields
                    n = fill_visible_fields(driver, info, resume_path)
                    result["fields_filled"] = result.get("fields_filled", 0) + n
                    print(f"    ✏️  filled {n} more field(s) on the current page")
                    continue
                print("    (no driver available to fill)")
                continue
            return False
        except (EOFError, KeyboardInterrupt):
            return False

def _click_submit(driver) -> dict:
    from selenium.webdriver.common.by import By
    for label in SUBMIT_HANDOFF_LABELS:
        try:
            els = driver.find_elements(By.XPATH, f"//button[contains(normalize-space(.),'{label}')]")
            for el in els:
                if el.is_displayed() and el.is_enabled():
                    driver.execute_script("arguments.scrollIntoView({block:'center'});", el)
                    time.sleep(0.4)
                    el.click()
                    time.sleep(3)
                    return {"ok": True, "label": label, "post_url": driver.current_url}
        except Exception:
            continue
    return {"ok": False, "label": "", "post_url": driver.current_url}

# ============================================================================
# Main Agent
# ============================================================================
class FormsAgent(Agent):
    name = "forms"

    def run(self, user_text: str, recent: list[dict], recalled: list[dict]) -> AgentResult:
        # 1. Resume
        try:
            resume = load_resume()
        except ResumeError:
            found = find_resume()
            if found is None:
                return AgentResult(direct_answer=(
                    "Can't find your resume. Create data/resume.json "
                    "(see data/resume.example.json) or run "
                    "`kian import-resume <path-to.pdf>`."
                ))
            from tools.resume import load_resume as _load
            resume = _load(found)

        info = build_info(resume)

        # 2. URLs
        urls = _extract_urls(user_text)
        source = "user message"
        if not urls:
            prev = _previous_assistant(recent)
            if prev:
                urls = _extract_urls(prev)
                source = "previous reply"
        
        if not urls:
            try:
                from tools.job_tracker import get_pending
                pending = get_pending(limit=_MAX_FORMS_PER_TURN)
                if pending:
                    urls = [p["url"] for p in pending if p.get("url")]
                    source = f"job tracker ({len(urls)} pending postings)"
                    log.info("forms: pulled %d URLs from tracker", len(urls))
            except Exception as e:
                log.warning("tracker read failed: %s", e)

        urls = [u for u in urls if url_is_safe(u)]
        if not urls:
            return AgentResult(direct_answer=(
                "I need a URL or recent postings to apply to. Try:\n"
                "  • 'apply to https://...'\n"
                "  • 'find data analyst jobs in NYC and apply' (one shot)\n"
                "  • run a jobs search first, then 'apply to those'\n\n"
                "Your tracker (~/Documents/jobs/kian_jobs_tracker.xlsx) has 0 pending postings."
            ))
        urls = urls[:_MAX_FORMS_PER_TURN]

        # 3. Launch Chrome + attach Selenium (Using our new robust method)
        screen_notify.takeover("launching", "KIAN Chrome profile")
        try:
            driver = get_robust_driver(port=9222)
        except Exception as e:
            log.exception("Chrome launch and attach completely failed.")
            return AgentResult(direct_answer=(
                f"Couldn't start or attach to Chrome: {e}\n\n"
                "Try closing Chrome manually or restarting the terminal."
            ))

        resume_pdf = str(DEFAULT_RESUME_PDF) if DEFAULT_RESUME_PDF.exists() else None
        lines = [f"Auto-applying to {len(urls)} posting(s) from {source}:\n"]
        screen_notify.boss(screen_notify.boss_phrase(
            f"Alright {{boss}}, starting on {len(urls)} applications. I'll fill each, "
            "leave the tab open, and ping you per job."))

        # 4. Resilient Execution Loop
        for i, url in enumerate(urls, 1):
            try:
                # Window safety check: Did the user close the tab?
                try:
                    _ = driver.current_window_handle
                except Exception:
                    log.warning("Lost active window. Shifting focus to latest available tab.")
                    if driver.window_handles:
                        driver.switch_to.window(driver.window_handles[-1])
                    else:
                        raise RuntimeError("All Chrome tabs were closed.")

                try:
                    company_guess = url.split("/").split(".")[-2].title() if "/" in url else "Company"
                except Exception:
                    company_guess = "Company"
                
                role_guess = info.get("current_title", "Data Analyst")
                screen_notify.boss(screen_notify.boss_phrase(f"Job {i}/{len(urls)} — opening {company_guess} and tailoring your resume, {{boss}}."))

                try:
                    pdf_path = write_tailored_pdf(
                        resume, role=role_guess, company=company_guess,
                        tailored_summary=resume.get("summary"),
                        tailored_cover_letter=resume.get("cover_letter"),
                    )
                except Exception as e:
                    log.warning("PDF generation failed: %s", e)
                    pdf_path = None

                upload_path = str(pdf_path) if pdf_path else resume_pdf

                # Navigate safely
                try:
                    driver.get(url)
                except Exception as nav_err:
                    log.error(f"Failed to load URL {url}: {nav_err}")
                    lines.append(f"• {url}\n    error: Navigation failed.")
                    continue 

                # Try Simplify Copilot
                try:
                    login_result = simplify_ensure_logged_in(driver)
                    if login_result.get("ok"):
                        screen_notify.takeover("triggering Simplify autofill on", company_guess)
                        simplify_autofill(driver)
                except Exception as e:
                    log.info("Simplify path skipped: %s", e)
                    login_result = {"ok": False}

                screen_notify.takeover("filling form", url[:60])
                
                # Apply sequence
                result = apply_to_url(driver, url, info, resume_path=upload_path)
                
                if login_result and login_result.get("password"):
                    try:
                        save_login(url, login_result.get("email", ""), login_result.get("password", ""))
                    except Exception:
                        pass

                status = result["status"]
                line = (
                    f"• {url}\n"
                    f"    status: {status}\n"
                    f"    fields filled: {result['fields_filled']}\n"
                    f"    steps advanced: {result['steps_advanced']}\n"
                    f"    playbook used: {'yes' if result['used_playbook'] else 'no'}"
                )

                filled_n = result.get("fields_filled", 0)
                if status == "login_wall":
                    line += "\n    🔐 needs login — sign in in the open Chrome tab, then re-run"
                    screen_notify.boss(screen_notify.boss_phrase(f"{company_guess} needs you to log in, {{boss}}. Tab's open."))
                elif status == "captcha":
                    line += "\n    🤖 CAPTCHA — solve in Chrome, then re-run"
                    screen_notify.boss(screen_notify.boss_phrase(f"CAPTCHA on {company_guess}, {{boss}} — needs your eyes."))
                elif status == "already_applied":
                    line += "\n    ✓ already applied previously"
                    try:
                        update_status(url, "APPLIED", notes="Already applied (detected on visit)")
                    except Exception:
                        pass
                else:
                    line += f"\n    ✓ filled {filled_n} field(s) — tab left open for your review"
                    line += "\n    (review it, then click Submit yourself)"
                    screen_notify.boss(screen_notify.boss_phrase(f"Boss, I got something — {company_guess} is filled and waiting. Review tab {i} and hit submit when ready."))
                    try:
                        update_status(url, "FILLED", notes=f"{filled_n} fields filled, awaiting review")
                    except Exception:
                        pass

                lines.append(line)
                
            except Exception as e:
                log.exception("Apply pipeline crashed for %s", url)
                lines.append(f"• {url}\n    error: {str(e)}")
                # CRITICAL: If an error happens here, move to the next job instead of crashing!
                continue

        # Post-loop check: If driver completely died, clean up.
        try:
            _ = driver.window_handles
        except Exception:
            try:
                driver.quit()
            except Exception:
                pass

        return AgentResult(
            direct_answer="\n\n".join(lines),
            facts=[f"Auto-applied to {len(urls)} posting(s) via tools/auto_apply"]
        )