from __future__ import annotations

import logging
import os
import re
import sys

# Silence HF/torch noise BEFORE importing anything that touches them.
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

from rich.console import Console
from rich.panel import Panel

from orchestrator.core import Orchestrator, load_config

console = Console()


def configure_logging(level: str = "INFO") -> None:
    os.makedirs("logs", exist_ok=True)
    # File handler keeps the full trail; console only shows WARNING+ so runs stay quiet.
    file_handler = logging.FileHandler("logs/kian.log")
    file_handler.setLevel(getattr(logging, level.upper(), logging.INFO))
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(name)s [%(levelname)s] %(message)s"))

    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setLevel(logging.WARNING)
    stderr_handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.handlers[:] = [file_handler, stderr_handler]

    for noisy in ("httpx", "httpcore", "urllib3", "sentence_transformers",
                  "transformers", "filelock"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    # HF Hub emits "unauthenticated requests" warnings at WARNING level —
    # we don't care, our use is anonymous on purpose. Push to ERROR.
    for very_noisy in ("huggingface_hub", "huggingface_hub.utils._http"):
        logging.getLogger(very_noisy).setLevel(logging.ERROR)


def one_shot(text: str, notify: bool = False, speak: bool = False) -> int:
    cfg = load_config()
    configure_logging(cfg["logging"]["level"])
    orch = Orchestrator(cfg)
    result = orch.handle(text)
    badge = f"[dim]route: {result['route']}[/dim]"
    console.print(Panel.fit(result["answer"], title="KIAN", subtitle=badge, border_style="cyan"))
    if speak:
        try:
            from tools.voice import speak as voice_speak
            voice_speak(result["answer"])
        except Exception as e:
            logging.getLogger("kian.cli").warning("voice failed: %s", e)
    if notify:
        try:
            from tools.osbridge import notify as macos_notify
            preview = result["answer"].split("\n\n")[0][:230]
            macos_notify(f"KIAN — {result['route']}", preview)
        except Exception as e:
            logging.getLogger("kian.cli").warning("notify failed: %s", e)
    elif not speak:
        console.print("[dim]tip: run `python kian.py` with no args for interactive REPL[/dim]")
    return 0


def repl() -> int:
    cfg = load_config()
    configure_logging(cfg["logging"]["level"])
    orch = Orchestrator(cfg)
    voice_on = False
    banner = (
        "[bold cyan]KIAN[/bold cyan] — Knowledge & Intelligence Autonomous Navigator\n"
        "Type a message, or one of: status, schedules, smoke, forget, doctor, help, exit\n"
        "Voice: type [bold]:voice on[/bold] / [bold]:voice off[/bold]"
    )
    console.print(Panel.fit(banner, border_style="cyan"))
    while True:
        try:
            text = console.input("[bold cyan]you[/bold cyan] > ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print()
            return 0
        if not text:
            continue
        low = text.lower()
        if low in {"exit", "quit", ":q"}:
            return 0
        if low in {"help", "?", ":h"}:
            console.print(Panel.fit(
                "Bareword commands (don't go through the LLM):\n"
                "  [bold]status[/bold]      models loaded, schedules, memory size\n"
                "  [bold]schedules[/bold]   list of active scheduled tasks\n"
                "  [bold]smoke[/bold]       run smoke test on every agent\n"
                "  [bold]forget[/bold]      wipe message history (asks first)\n"
                "  [bold]doctor[/bold]      health checks\n"
                "  [bold]:voice on[/bold]   speak replies via macOS TTS (Tom)\n"
                "  [bold]:voice off[/bold]  silence\n"
                "  [bold]exit[/bold]        leave REPL",
                title="help", border_style="dim",
            ))
            continue
        if low.startswith(":voice"):
            if "off" in low:
                voice_on = False
                console.print("[dim]voice off[/dim]")
            else:
                voice_on = True
                console.print("[dim]voice on (Tom)[/dim]")
            continue
        # Strip `kian "..."` / `kian ...` prefix if user typed the shell form
        # by mistake while inside the REPL. Same for `python kian.py "..."`.
        stripped = re.sub(
            r'^\s*(?:python\s+)?(?:[\w./\-]*kian(?:\.py)?)\s+',
            "", text, flags=re.IGNORECASE,
        )
        if stripped != text:
            # Also strip surrounding quotes if present
            stripped = stripped.strip()
            if (stripped.startswith('"') and stripped.endswith('"')) or \
               (stripped.startswith("'") and stripped.endswith("'")):
                stripped = stripped[1:-1]
            text = stripped

        # Bareword subcommands intercept BEFORE the LLM sees the message.
        # Without this, "status" gets routed to chat and the planner answers
        # as if it were a question.
        if not text.strip():
            continue
        first_word = text.split()[0].lower()
        if first_word in SUBCOMMANDS and len(text.split()) == 1:
            SUBCOMMANDS[first_word]([])
            continue
        # "status --foo" style: also dispatch
        if first_word in SUBCOMMANDS and text.split()[1:2] and text.split()[1].startswith("-"):
            SUBCOMMANDS[first_word](text.split()[1:])
            continue

        # Catch SHELL commands typed by mistake — but only when they actually
        # LOOK like shell commands. "open youtube" is a real KIAN intent;
        # "source ~/.zshrc" is a shell command. The patterns require the
        # tell-tale syntax (paths, flags, well-known subcommands) so we
        # don't false-positive on natural language.
        SHELL_PATTERNS = (
            re.compile(r"^\s*source\s+[~/]"),                  # source /path or ~/...
            re.compile(r"^\s*cd(?:\s+[/~.]|\s*$)"),            # cd /, cd ~, cd ../, cd
            re.compile(r"^\s*pip\d?\s+(install|uninstall|list|freeze|show|search)\b"),
            re.compile(r"^\s*brew\s+(install|uninstall|update|upgrade|list|search|tap)\b"),
            re.compile(r"^\s*git\s+(status|commit|push|pull|clone|add|checkout|merge|rebase|log|diff|fetch|init)\b"),
            re.compile(r"^\s*ollama\s+(serve|run|pull|list|rm|cp|create)\b"),
            re.compile(r"^\s*chmod\s+[+\-=]?\w"),
            re.compile(r"^\s*mkdir\s+(-p\s+)?[/~.]"),
            re.compile(r"^\s*rm\s+(-[rRf]+\s+)?[/~.]"),
            re.compile(r"^\s*cat\s+[/~.]"),                    # cat /path (not "cat videos")
            re.compile(r"^\s*\./"),                            # ./script.sh
            re.compile(r"^\s*bash\s+[\w./~-]+\.sh"),
            re.compile(r"^\s*sh\s+[\w./~-]+\.sh"),
            re.compile(r"^\s*python\d?\s+[\w./~-]+\.py"),      # python foo.py
            re.compile(r"^\s*ls(?:\s+-[a-zA-Z]+|\s+[~/.]|\s*$)"),  # ls, ls -la, ls ~/
            re.compile(r"^\s*echo\s+\$"),                      # echo $VAR
            re.compile(r"^\s*export\s+\w+="),                  # export FOO=bar
        )
        if any(p.match(text) for p in SHELL_PATTERNS):
            console.print(Panel.fit(
                f"That looks like a shell command, the owner. KIAN's REPL only "
                f"talks to me — not your shell.\n\n"
                f"  • Type [bold]exit[/bold] to leave KIAN, then run it in zsh\n"
                f"  • Or open a new terminal tab (Cmd+T) to run shell commands "
                f"while leaving this REPL open",
                title="shell vs KIAN", border_style="yellow",
            ))
            continue
        result = orch.handle(text)
        console.print(Panel.fit(result["answer"], title=f"KIAN ({result['route']})", border_style="cyan"))
        if voice_on:
            try:
                from tools.voice import speak as voice_speak
                voice_speak(result["answer"])
            except Exception:
                pass


def _cmd_forget(args: list[str]) -> int:
    """Wipe message history. Keeps facts unless --all is passed."""
    cfg = load_config()
    configure_logging(cfg["logging"]["level"])
    import sqlite3
    db = cfg["paths"]["db_file"]
    if not os.path.exists(db):
        console.print("[yellow]No memory database at[/yellow] " + db)
        return 0
    wipe_all = "--all" in args
    conn = sqlite3.connect(db)
    cur = conn.execute("SELECT COUNT(*) FROM messages")
    msg_count = cur.fetchone()[0]
    cur = conn.execute("SELECT COUNT(*) FROM facts")
    fact_count = cur.fetchone()[0]
    console.print(
        f"About to delete [red]{msg_count} message(s)[/red]"
        + (f" AND [red]{fact_count} long-term fact(s)[/red]" if wipe_all else "")
    )
    try:
        ans = console.input("Confirm? [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        console.print()
        return 1
    if ans not in ("y", "yes"):
        console.print("[dim]cancelled[/dim]")
        return 0
    conn.execute("DELETE FROM messages")
    if wipe_all:
        conn.execute("DELETE FROM facts")
    conn.commit()
    conn.close()
    console.print("[green]done[/green]")
    return 0


def _cmd_status(args: list[str]) -> int:
    """Print model + memory + schedule status, including RAM usage."""
    cfg = load_config()
    configure_logging(cfg["logging"]["level"])
    import sqlite3
    import requests as _req
    from orchestrator.llm import OllamaClient
    from tools.scheduler import list_schedules

    console.print("[bold cyan]KIAN status[/bold cyan]")

    # Ollama
    llm = OllamaClient(cfg["ollama"]["host"], timeout=5)
    if llm.ping():
        try:
            models = llm.list_models()
            console.print(f"  Ollama: [green]up[/green] @ {cfg['ollama']['host']}")
            console.print(f"  Models pulled: {', '.join(models) or '(none)'}")
        except Exception as e:
            console.print(f"  Ollama: [yellow]ping ok but list_models failed: {e}[/yellow]")

        # Models CURRENTLY LOADED in RAM (Ollama /api/ps)
        try:
            r = _req.get(f"{cfg['ollama']['host']}/api/ps", timeout=3)
            r.raise_for_status()
            loaded = r.json().get("models", [])
            if loaded:
                console.print("  [bold]Loaded in RAM right now:[/bold]")
                total_size = 0
                for m in loaded:
                    size_gb = m.get("size_vram", m.get("size", 0)) / (1024**3)
                    total_size += size_gb
                    until = m.get("expires_at", "?")
                    console.print(f"    • {m['name']}  ~{size_gb:.1f} GB  (unloads at {until})")
                console.print(f"  [dim]Total LLM RAM: ~{total_size:.1f} GB[/dim]")
            else:
                console.print("  [dim]No models currently loaded in RAM[/dim]")
        except Exception:
            pass
    else:
        console.print(f"  Ollama: [red]down[/red] @ {cfg['ollama']['host']}")

    # System RAM picture (psutil)
    try:
        import psutil
        vm = psutil.virtual_memory()
        free_gb = vm.available / (1024**3)
        total_gb = vm.total / (1024**3)
        pct = vm.percent
        color = "green" if pct < 60 else ("yellow" if pct < 80 else "red")
        console.print(f"  System RAM: [{color}]{pct:.0f}% used[/{color}]  "
                       f"({free_gb:.1f} GB free of {total_gb:.0f} GB)")
    except Exception:
        pass

    # Configured models
    console.print(f"  Router model: {cfg['models']['router']}")
    console.print(f"  Planner model: {cfg['models']['planner']}")
    console.print(f"  Planner (Telugu): {cfg['models'].get('planner_telugu', '(none)')}")
    console.print(f"  Embedder: {cfg['models']['embedder']}")

    # Memory
    db = cfg["paths"]["db_file"]
    if os.path.exists(db):
        conn = sqlite3.connect(db)
        msg_count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        fact_count = conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
        sess_count = conn.execute("SELECT COUNT(DISTINCT session_id) FROM messages").fetchone()[0]
        conn.close()
        console.print(
            f"  Memory: {msg_count} messages, {fact_count} long-term facts, "
            f"across {sess_count} session(s)"
        )
    else:
        console.print("  Memory: [yellow]no db yet[/yellow]")

    # Schedules
    scheds = list_schedules()
    console.print(f"  Schedules: {len(scheds)} loaded into launchd")
    for s in scheds[:10]:
        from tools.scheduler import describe_schedule
        console.print(f"    • {s['label']} — {describe_schedule(s)} — {s['prompt']!r}")
    return 0


def _cmd_schedules(args: list[str]) -> int:
    """Shorthand for 'list my schedules' — skips the full LLM pipeline."""
    from tools.scheduler import describe_schedule, list_schedules
    scheds = list_schedules()
    if not scheds:
        console.print("[dim]No scheduled tasks.[/dim]")
        return 0
    console.print("[bold]Scheduled tasks:[/bold]")
    for s in scheds:
        console.print(f"  • {s['label']} — {describe_schedule(s)} — {s['prompt']!r}")
    return 0


def _cmd_doctor(args: list[str]) -> int:
    """Health checks for everything KIAN depends on."""
    cfg = load_config()
    configure_logging(cfg["logging"]["level"])
    from orchestrator.llm import OllamaClient

    checks: list[tuple[str, bool, str]] = []  # (name, ok, detail)

    # Python deps
    for mod in ("yaml", "requests", "httpx", "bs4", "numpy",
                "sentence_transformers", "rich"):
        try:
            __import__(mod)
            checks.append((f"import {mod}", True, ""))
        except Exception as e:
            checks.append((f"import {mod}", False, str(e)))

    # Optional deps
    for mod, label in (("ddgs", "DDG search (ddgs)"),
                        ("selenium", "form filling (selenium)"),
                        ("vosk", "voice STT (vosk)")):
        try:
            __import__(mod)
            checks.append((label, True, ""))
        except Exception:
            checks.append((label, False, "(optional — not installed)"))

    # Ollama
    llm = OllamaClient(cfg["ollama"]["host"], timeout=5)
    if llm.ping():
        try:
            models = llm.list_models()
            for needed in (cfg["models"]["router"], cfg["models"]["planner"]):
                checks.append((f"model {needed}", needed in models,
                                "" if needed in models else "not pulled — run setup.sh"))
            tel = cfg["models"].get("planner_telugu")
            if tel:
                checks.append((f"telugu model {tel}", tel in models,
                                "" if tel in models else "optional — bash scripts/get_telugu_model.sh"))
        except Exception as e:
            checks.append(("ollama list models", False, str(e)))
    else:
        checks.append(("ollama up", False, f"can't reach {cfg['ollama']['host']}"))

    # File system
    for sub in ("data", "logs", "scripts"):
        p = os.path.join(os.getcwd(), sub)
        checks.append((f"dir {sub}/", os.path.isdir(p), ""))

    # Resume
    resume_path = os.path.join("data", "resume.json")
    checks.append((
        "data/resume.json",
        os.path.exists(resume_path),
        "" if os.path.exists(resume_path) else "(needed for forms agent)",
    ))

    # Print
    console.print("[bold cyan]KIAN doctor[/bold cyan]")
    ok_count = 0
    for name, ok, detail in checks:
        mark = "[green]✓[/green]" if ok else "[red]✗[/red]"
        suffix = f" [dim]{detail}[/dim]" if detail else ""
        console.print(f"  {mark} {name}{suffix}")
        if ok:
            ok_count += 1
    console.print(f"\n[dim]{ok_count}/{len(checks)} checks passed[/dim]")
    return 0 if ok_count == len(checks) else 1


def _cmd_smoke(args: list[str]) -> int:
    """Run the smoke harness against every registered agent."""
    cfg = load_config()
    configure_logging(cfg["logging"]["level"])
    from agents.smoke import failed_agents, run_smoke, summary_line, write_smoke_log
    from pathlib import Path
    from tools.osbridge import notify
    orch = Orchestrator(cfg)
    console.print("[bold cyan]KIAN smoke — running every agent…[/bold cyan]")
    results = run_smoke(orch)
    log_path = write_smoke_log(results, Path("logs"))
    for r in results:
        mark = "[dim]SKIP[/dim]" if r.skipped else ("[green]✓[/green]" if r.ok else "[red]✗[/red]")
        console.print(f"  {mark} {r.name:14s} {r.duration_ms:5d}ms  {r.detail[:100]}")
    console.print(f"\n[bold]{summary_line(results)}[/bold]  →  {log_path}")
    fails = failed_agents(results)
    if fails:
        try:
            notify("KIAN smoke — failures",
                    f"Failed: {', '.join(fails)}. See {log_path.name}")
        except Exception:
            pass
        return 1
    return 0


def _cmd_apply_repair(args: list[str]) -> int:
    """Apply a previously-proposed repair patch."""
    if not args:
        console.print("[red]Usage:[/red] python kian.py apply-repair <proposal-id>")
        console.print("Available proposals:")
        from pathlib import Path
        for p in sorted(Path("logs/repair-proposals").glob("repair-*.json"))[-10:]:
            console.print(f"  {p.stem.replace('repair-', '')}")
        return 1
    import json
    from pathlib import Path
    pid = args[0]
    path = Path("logs/repair-proposals") / f"repair-{pid}.json"
    if not path.exists():
        console.print(f"[red]No proposal at[/red] {path}")
        return 1
    data = json.loads(path.read_text())
    applied = 0
    failed = 0
    for p in data.get("proposals", []):
        if not p.get("ok"):
            console.print(f"  [dim]skip[/dim] {p.get('test_id','?')}: not a valid proposal")
            continue
        prop = p["proposal"]
        target = Path(prop.get("file", ""))
        if not target.exists():
            console.print(f"  [red]✗[/red] {prop.get('file')} doesn't exist")
            failed += 1
            continue
        original = target.read_text()
        if prop.get("find") not in original:
            console.print(f"  [red]✗[/red] {target.name}: 'find' string not present")
            failed += 1
            continue
        if original.count(prop["find"]) > 1:
            console.print(f"  [red]✗[/red] {target.name}: 'find' string appears more than once")
            failed += 1
            continue
        new = original.replace(prop["find"], prop["replace"])
        target.write_text(new)
        console.print(f"  [green]✓[/green] {target.name}: {prop.get('summary','')[:80]}")
        applied += 1
    console.print(f"\nApplied {applied}, failed {failed}. "
                   "Now run [bold]python kian.py smoke[/bold] or pytest to verify.")
    return 0


def _cmd_import_resume(args: list[str]) -> int:
    """Import a PDF resume into data/resume.json.

    Usage: python kian.py import-resume /path/to/resume.pdf
    """
    if not args:
        console.print("[red]Usage:[/red] python kian.py import-resume <path-to-pdf>")
        return 1
    pdf = args[0]
    try:
        from pathlib import Path
        from tools.resume_pdf import import_pdf_to_json
    except ImportError as e:
        console.print(f"[red]pdfplumber not installed:[/red] {e}")
        console.print("Run: pip install pdfplumber")
        return 1
    pdf_path = Path(pdf).expanduser()
    if not pdf_path.exists():
        console.print(f"[red]No file at[/red] {pdf_path}")
        return 1
    console.print(f"Reading {pdf_path}...")
    try:
        parsed = import_pdf_to_json(pdf_path)
    except Exception as e:
        console.print(f"[red]Failed:[/red] {e}")
        return 1
    console.print(f"[green]✓[/green] Wrote ~/KIAN/data/resume.json")
    console.print(f"  Name: {parsed.get('full_name')}")
    console.print(f"  Email: {parsed.get('email')}")
    console.print(f"  Phone: {parsed.get('phone')}")
    console.print(f"  Location: {parsed.get('city')}, {parsed.get('state')}")
    skills = parsed.get('skills', [])
    if isinstance(skills, list):
        console.print(f"  Skills ({len(skills)}): {', '.join(skills[:8])}{'...' if len(skills) > 8 else ''}")
    console.print(f"\n[dim]Review with: open -a 'Visual Studio Code' data/resume.json[/dim]")
    return 0


SUBCOMMANDS = {
    "forget": _cmd_forget,
    "status": _cmd_status,
    "schedules": _cmd_schedules,
    "doctor": _cmd_doctor,
    "import-resume": _cmd_import_resume,
    "smoke": _cmd_smoke,
    "apply-repair": _cmd_apply_repair,
}


def main() -> int:
    args = sys.argv[1:]
    # Strip flags FIRST so 'python kian.py --notify smoke' dispatches the
    # smoke subcommand correctly.
    notify = False
    yes_submit = False
    speak = False
    if "--notify" in args:
        notify = True
        args = [a for a in args if a != "--notify"]
    if "--yes-submit" in args:
        yes_submit = True
        os.environ["KIAN_AUTO_SUBMIT"] = "1"
        args = [a for a in args if a != "--yes-submit"]
    if "--speak" in args:
        speak = True
        args = [a for a in args if a != "--speak"]
    # Now: subcommand? (bareword first arg)
    if args and args[0] in SUBCOMMANDS:
        return SUBCOMMANDS[args[0]](args[1:])
    if args:
        return one_shot(" ".join(args), notify=notify, speak=speak)
    return repl()


if __name__ == "__main__":
    sys.exit(main())
