from __future__ import annotations

"""Smoke harness — runs each registered agent against a canned input and
reports which work. Used by `kian smoke` and the 9am daily schedule.

Each agent gets one "obviously valid" call. If it doesn't crash and returns
something reasonable, it passes. The smoke test is intentionally shallow —
it's a heartbeat, not a correctness test.
"""

import logging
import signal
import time
import traceback
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

log = logging.getLogger("kian.smoke")


class _SmokeTimeout(Exception):
    pass


@contextmanager
def _hard_timeout(seconds: int):
    """Hard kill an agent that hangs past the budget. Uses SIGALRM (Unix-only)."""
    def _h(_signum, _frame):
        raise _SmokeTimeout(f"hard timeout after {seconds}s")
    old = signal.signal(signal.SIGALRM, _h)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


@dataclass
class AgentSmokeResult:
    name: str
    ok: bool
    duration_ms: int
    detail: str  # one-line summary or error
    skipped: bool = False


# Canned inputs that should not have side effects or trigger network calls
# beyond what the agent normally would. The forms/email/calendar agents
# are special-cased because they touch the OS.
CANNED_INPUTS: dict[str, str] = {
    "research": "what is the apple m2 chip",
    "finance": "summarize ~/Documents/no-such-file.csv",   # should report missing file, not crash
    "projects": "what can you do",                           # no scaffold intent — returns help
    "social": "draft a one-liner about shipping a new feature",
    "actions": "open them",                                  # no urls present → friendly message
    "scheduler": "list my schedules",
    "forms": "fill out my application",                      # no url → friendly message
    "jobs": "find data analyst jobs in Jersey City",
    "calendar": "what's on my calendar today",
    "journal": "what did I journal yesterday",
    "health": "how much water did I drink today",
    "code_reviewer": "review the diff at no-such-repo",
    "email_draft": "draft an email to nobody@example.com about hello",
}


def _run_one(name: str, agent, user_text: str, timeout_s: int = 60) -> AgentSmokeResult:
    t0 = time.time()
    try:
        with _hard_timeout(timeout_s):
            result = agent.run(user_text, recent=[], recalled=[])
    except _SmokeTimeout as e:
        elapsed = int((time.time() - t0) * 1000)
        return AgentSmokeResult(
            name=name, ok=False, duration_ms=elapsed,
            detail=f"hung — killed at {timeout_s}s budget",
        )
    except Exception as e:
        elapsed = int((time.time() - t0) * 1000)
        return AgentSmokeResult(
            name=name, ok=False, duration_ms=elapsed,
            detail=f"crashed: {type(e).__name__}: {str(e)[:120]}",
        )
    elapsed = int((time.time() - t0) * 1000)
    if elapsed > timeout_s * 1000:
        return AgentSmokeResult(
            name=name, ok=False, duration_ms=elapsed,
            detail=f"too slow ({elapsed}ms > {int(timeout_s*1000)}ms)",
        )
    # An agent passes if it returned ANY non-None AgentResult-ish object
    if result is None:
        return AgentSmokeResult(name=name, ok=False, duration_ms=elapsed,
                                  detail="returned None")
    # Look for content
    has_direct = bool(getattr(result, "direct_answer", None))
    has_ctx = bool(getattr(result, "tool_context", None))
    if not (has_direct or has_ctx):
        return AgentSmokeResult(name=name, ok=False, duration_ms=elapsed,
                                  detail="empty result (no direct_answer or tool_context)")
    # Build a short detail line
    answer = (getattr(result, "direct_answer", "") or
                getattr(result, "tool_context", "") or "")
    detail = answer.strip().split("\n")[0][:140]
    return AgentSmokeResult(name=name, ok=True, duration_ms=elapsed, detail=detail)


def run_smoke(orchestrator) -> list[AgentSmokeResult]:
    """Run smoke on every registered agent in the orchestrator."""
    results: list[AgentSmokeResult] = []
    for name, agent in orchestrator.agents.items():
        input_text = CANNED_INPUTS.get(name)
        if input_text is None:
            results.append(AgentSmokeResult(
                name=name, ok=True, duration_ms=0, detail="(no canned input)", skipped=True,
            ))
            continue
        log.info("smoke: %s …", name)
        results.append(_run_one(name, agent, input_text))
    return results


def write_smoke_log(results: list[AgentSmokeResult], logs_dir: Path) -> Path:
    """Append a smoke run to logs/smoke-YYYY-MM-DD.log. Returns the path written."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    date = datetime.now().strftime("%Y-%m-%d")
    path = logs_dir / f"smoke-{date}.log"
    with open(path, "a") as f:
        f.write(f"\n=== smoke run @ {datetime.now().isoformat(timespec='seconds')} ===\n")
        for r in results:
            mark = "SKIP" if r.skipped else ("PASS" if r.ok else "FAIL")
            f.write(f"  [{mark}] {r.name:14s} {r.duration_ms:5d}ms  {r.detail}\n")
    return path


def summary_line(results: list[AgentSmokeResult]) -> str:
    pass_n = sum(1 for r in results if r.ok and not r.skipped)
    fail_n = sum(1 for r in results if not r.ok and not r.skipped)
    skip_n = sum(1 for r in results if r.skipped)
    return f"smoke: {pass_n} passed, {fail_n} failed, {skip_n} skipped"


def failed_agents(results: list[AgentSmokeResult]) -> list[str]:
    return [r.name for r in results if not r.ok and not r.skipped]
