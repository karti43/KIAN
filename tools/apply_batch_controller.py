"""
kian/tools/apply_batch_controller.py
--------------------------------------
Wraps the job-apply loop with memory awareness, replacing whatever
raw loop currently exists in agents/forms.py.

WHY THIS EXISTS
---------------
The previous fix (open every job in its own new tab so they don't
overwrite each other) is correct UX but wrong for an 8GB machine —
5 LinkedIn/Indeed tabs open simultaneously, on top of Ollama holding
a model and the embedder in memory, is exactly what pushes the
system into the jetsam death-spiral seen in the diagnostic logs.

This controller:
  - Checks memory BEFORE starting the batch at all (refuses if critical)
  - Caps concurrently open job tabs to MAX_OPEN_TABS (default 2)
  - Auto-closes the oldest tab when the cap is exceeded, with a clear
    warning so you know a tab was closed without being submitted
  - Re-checks memory before EACH job, stopping the batch early
    (rather than crashing) if memory drops below the safe threshold
  - Reduces default batch size from 5 to 3

HOW TO WIRE IT IN
-----------------
In agents/forms.py, find the loop that currently does something like:

    for url in job_urls:
        ...
        apply_to_url(driver, url, info, resume_path)
        screen_notify.boss_notify(f"Job {i}/{n} — ...")

Replace the whole loop with:

    from tools.apply_batch_controller import run_apply_batch

    summary = run_apply_batch(
        job_urls=job_urls,
        applicant_info=info,
        resume_path_fn=lambda url: write_tailored_pdf(...),  # your existing resume fn
    )
"""
from __future__ import annotations

import logging
import os
import time
from typing import Callable, Optional

from tools.chrome_session import ChromeSession
from tools.memory_guard import is_memory_critical, memory_report
from tools.auto_apply import apply_to_url

log = logging.getLogger("kian.tools.apply_batch_controller")

# Tune via environment variables without touching code:
#   export KIAN_MAX_APPLY_BATCH=3
#   export KIAN_MAX_OPEN_TABS=2
MAX_BATCH_SIZE = int(os.environ.get("KIAN_MAX_APPLY_BATCH", "3"))
MAX_OPEN_TABS  = int(os.environ.get("KIAN_MAX_OPEN_TABS", "2"))
MEMORY_CHECK_MIN_MB = float(os.environ.get("KIAN_MIN_FREE_MB", "700"))


def run_apply_batch(
    job_urls: list[str],
    applicant_info: dict,
    resume_path_fn: Callable[[str], Optional[str]],
    notify_fn: Optional[Callable[[str], None]] = None,
) -> dict:
    """
    Process a batch of job applications with memory-aware tab management.

    Parameters
    ----------
    job_urls       : list of job posting URLs to apply to
    applicant_info : dict passed through to apply_to_url for each job
    resume_path_fn : callable(url) -> path to the tailored resume PDF
                      for that specific job (your existing resume writer)
    notify_fn      : optional callable(str) for status messages —
                      defaults to logging if not provided

    Returns
    -------
    dict with keys: applied (int), skipped_memory (int), failed (int),
                    stopped_early (bool)
    """
    notify = notify_fn or (lambda msg: log.info("apply-batch: %s", msg))

    if is_memory_critical(MEMORY_CHECK_MIN_MB):
        notify(
            "Memory is too low to safely start applying right now. "
            "Close some apps (Safari, Photos) and try again in a moment."
        )
        return {"applied": 0, "skipped_memory": len(job_urls),
                "failed": 0, "stopped_early": True}

    log.info("Starting apply batch — %s", memory_report())

    batch = job_urls[:MAX_BATCH_SIZE]
    if len(job_urls) > MAX_BATCH_SIZE:
        log.info(
            "Batch capped to %d jobs (of %d requested) to protect memory.",
            MAX_BATCH_SIZE, len(job_urls),
        )

    applied = 0
    failed = 0
    stopped_early = False
    open_job_tabs: list[str] = []   # window handles we've opened for jobs

    notify(
        f"Starting on {len(batch)} application(s). I'll fill each, "
        f"keep up to {MAX_OPEN_TABS} tabs open at a time for your review, "
        f"and check memory between each one."
    )

    for i, url in enumerate(batch, start=1):
        # Re-check memory before EVERY job, not just at batch start —
        # this is what stops a long batch from crashing the machine
        # halfway through.
        if is_memory_critical(MEMORY_CHECK_MIN_MB):
            notify(
                f"Stopping after {applied} application(s) — memory got too "
                f"low to safely continue. The rest weren't started."
            )
            stopped_early = True
            break

        notify(f"Job {i}/{len(batch)} — opening and tailoring your resume.")

        resume_path = None
        try:
            resume_path = resume_path_fn(url)
        except Exception as exc:
            log.warning("resume generation failed for %s: %s", url, exc)

        # Cap concurrently open tabs BEFORE opening a new one
        driver = ChromeSession.get()
        if len(open_job_tabs) >= MAX_OPEN_TABS:
            closed = ChromeSession.close_oldest_tab()
            if closed:
                oldest = open_job_tabs.pop(0)
                log.warning(
                    "Auto-closed oldest review tab to protect memory "
                    "(it may not have been submitted yet)."
                )

        try:
            filled = apply_to_url(driver, url, applicant_info, resume_path)
            open_job_tabs.append(driver.current_window_handle)
            applied += 1
            notify(
                f"Job {i}/{len(batch)} filled ({filled} fields) and "
                f"waiting in a tab — review and submit when ready."
            )
        except Exception as exc:
            log.error("apply failed for %s: %s", url, exc)
            failed += 1
            notify(f"Job {i}/{len(batch)} hit an error — skipping it.")

        # Small pause between jobs gives the OS a moment to settle
        # memory before the next allocation spike.
        time.sleep(1.0)

    log.info(
        "Apply batch done — applied=%d failed=%d stopped_early=%s — %s",
        applied, failed, stopped_early, memory_report(),
    )

    return {
        "applied": applied,
        "skipped_memory": len(job_urls) - len(batch) if not stopped_early else len(job_urls) - applied - failed,
        "failed": failed,
        "stopped_early": stopped_early,
    }
