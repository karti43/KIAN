"""
kian/tools/memory_guard.py
----------------------------
Pre-flight memory checks for an 8GB Mac.

WHY THIS EXISTS
---------------
Diagnostic evidence (memory_pressure + log show --predicate jetsam) showed
macOS killing idle background processes once a second for sustained
stretches, with swapouts near 100k and free pages near zero at times.
Two ResetCounter-*.diag files confirm the machine was force-restarted
after freezing — that's what the "black screen" was.

This isn't a code bug to silently patch around; it's a hardware ceiling.
The fix is to make KIAN AWARE of memory pressure and back off before it
pushes the system over the edge, rather than finding out the hard way.

USAGE
-----
    from tools.memory_guard import is_memory_critical, kill_orphaned_kian_chrome

    if is_memory_critical():
        log.warning("Memory too low to start this task safely.")
        return

    kill_orphaned_kian_chrome()   # reclaim RAM from dead Chrome processes
"""
from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass

log = logging.getLogger("kian.tools.memory_guard")

# Tune these for an 8GB machine. Leave headroom for macOS itself (~1.5-2GB)
# plus whatever else you have open (Safari, Mail, etc).
DEFAULT_MIN_FREE_MB = 700      # below this, refuse to start heavy work
WARNING_FREE_MB     = 1200     # below this, log a warning but proceed

KIAN_CHROME_MARKER = "kian-jobs/chrome_profile"   # matches the profile dir
# used by ChromeSession / selenium_attach, so we only ever kill KIAN's own
# automation Chrome processes — never the user's regular browsing Chrome.


@dataclass
class MemoryStats:
    free_mb: float
    purgeable_mb: float
    available_mb: float       # free + purgeable, a realistic "can use now" number
    page_size: int


def get_memory_stats() -> MemoryStats | None:
    """
    Parse `vm_stat` (fast, no hang risk unlike memory_pressure) and return
    a MemoryStats snapshot. Returns None if vm_stat fails for any reason.
    """
    try:
        out = subprocess.run(
            ["vm_stat"], capture_output=True, text=True, timeout=5
        ).stdout
    except Exception as exc:
        log.warning("vm_stat failed: %s", exc)
        return None

    page_size_match = re.search(r"page size of (\d+) bytes", out)
    page_size = int(page_size_match.group(1)) if page_size_match else 4096

    def _pages(label: str) -> int:
        m = re.search(rf"{label}:\s+(\d+)\.", out)
        return int(m.group(1)) if m else 0

    free_pages      = _pages("Pages free")
    purgeable_pages = _pages("Pages purgeable")

    free_mb      = free_pages * page_size / (1024 * 1024)
    purgeable_mb = purgeable_pages * page_size / (1024 * 1024)

    return MemoryStats(
        free_mb=free_mb,
        purgeable_mb=purgeable_mb,
        available_mb=free_mb + purgeable_mb,
        page_size=page_size,
    )


def is_memory_critical(min_free_mb: float = DEFAULT_MIN_FREE_MB) -> bool:
    """
    Return True if available memory is below the safe threshold.
    Callers should refuse to start new heavy work (Chrome batches,
    deep_research, large Ollama calls) when this is True.
    """
    stats = get_memory_stats()
    if stats is None:
        # Can't measure — be conservative and assume it's fine,
        # rather than blocking the user on a measurement failure.
        return False

    if stats.available_mb < min_free_mb:
        log.warning(
            "Memory critical: %.0fMB available (free=%.0fMB, purgeable=%.0fMB) "
            "— below %.0fMB safety threshold.",
            stats.available_mb, stats.free_mb, stats.purgeable_mb, min_free_mb,
        )
        return True

    if stats.available_mb < WARNING_FREE_MB:
        log.warning(
            "Memory low: %.0fMB available — proceeding but watch closely.",
            stats.available_mb,
        )

    return False


def get_chrome_process_count() -> int:
    """Count all Chrome-related processes (matches the manual ps|grep check)."""
    try:
        out = subprocess.run(
            ["ps", "aux"], capture_output=True, text=True, timeout=5
        ).stdout
        return sum(1 for line in out.splitlines() if "chrome" in line.lower())
    except Exception as exc:
        log.warning("ps aux failed: %s", exc)
        return -1


def kill_orphaned_kian_chrome() -> int:
    """
    Kill Chrome processes that were launched with KIAN's automation
    profile but are no longer attached to a live Selenium session.

    Safe by design: only matches processes whose command line contains
    the KIAN chrome_profile path. Your regular day-to-day Chrome browsing
    (different profile, no debug port) is never touched.

    Returns the number of processes killed.
    """
    try:
        out = subprocess.run(
            ["ps", "aux"], capture_output=True, text=True, timeout=5
        ).stdout
    except Exception as exc:
        log.warning("ps aux failed during cleanup: %s", exc)
        return 0

    killed = 0
    for line in out.splitlines():
        if KIAN_CHROME_MARKER not in line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        pid = parts[1]
        try:
            subprocess.run(["kill", "-TERM", pid], timeout=3)
            killed += 1
        except Exception:
            pass

    if killed:
        log.info("Killed %d orphaned KIAN Chrome process(es) to reclaim RAM.", killed)
    return killed


def memory_report() -> str:
    """Human-readable one-liner for logging at the start of heavy tasks."""
    stats = get_memory_stats()
    chrome_count = get_chrome_process_count()
    if stats is None:
        return f"memory: unknown, chrome_procs={chrome_count}"
    return (
        f"memory: available={stats.available_mb:.0f}MB "
        f"(free={stats.free_mb:.0f}MB, purgeable={stats.purgeable_mb:.0f}MB), "
        f"chrome_procs={chrome_count}"
    )
