from __future__ import annotations

"""Self-repair agent — runs pytest, parses failures, asks the planner LLM
for a patch, writes the proposal to logs/repair-proposals/ for human review.

SAFE BY DEFAULT — never auto-applies. the owner reviews and approves with
  python kian.py apply-repair <id>
"""

import json
import logging
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path

from .base import Agent, AgentResult

log = logging.getLogger("kian.agents.self_repair")

ROOT = Path.home() / "KIAN"
PROPOSALS_DIR = ROOT / "logs" / "repair-proposals"

PYTEST_FAILURE_RE = re.compile(
    r"FAILED\s+(?P<test_id>[\w./\-:]+::\w+(?:::\w+)*)\s+-\s+(?P<error>.+?)$",
    re.MULTILINE,
)


def _run_pytest() -> tuple[bool, str, list[dict]]:
    """Run pytest; return (all_passed, full_stdout, parsed_failures)."""
    try:
        r = subprocess.run(
            ["pytest", "tests", "-q", "--tb=short", "--no-header"],
            cwd=str(ROOT),
            env={"PATH": str(ROOT / ".venv" / "bin") + ":/usr/bin:/bin"},
            capture_output=True, text=True, timeout=120,
        )
    except subprocess.TimeoutExpired:
        return False, "(pytest timed out)", []
    output = r.stdout + "\n" + r.stderr
    failures = [
        {"test_id": m.group("test_id"), "error": m.group("error").strip()[:300]}
        for m in PYTEST_FAILURE_RE.finditer(output)
    ]
    return (r.returncode == 0 and not failures), output, failures


def _which_file(test_id: str) -> Path | None:
    """tests/test_foo.py::TestBar::test_baz → tests/test_foo.py"""
    path_part = test_id.split("::")[0]
    p = ROOT / path_part
    return p if p.exists() else None


REPAIR_SYSTEM = (
    "You are repairing a single failing pytest in a small Python codebase. "
    "You will see: (1) the test ID, (2) the error, (3) the test file, "
    "(4) the implicated source file. Propose the SMALLEST possible patch "
    "to make the test pass. Reply in STRICT JSON:\n"
    '{"summary": "<one line, what changed and why>",'
    ' "file": "<absolute path to edit>",'
    ' "find": "<exact existing string to replace>",'
    ' "replace": "<new string>",'
    ' "confidence": <0.0-1.0>}\n'
    "Rules:\n"
    "- `find` must appear EXACTLY ONCE in the file. Include enough surrounding "
    "context to make it unique.\n"
    "- Do not invent new files, new tests, or unrelated changes.\n"
    "- If you genuinely can't fix it, set confidence to 0 and put the reason in summary."
)


def _propose_one(failure: dict, planner) -> dict:
    test_file = _which_file(failure["test_id"])
    if test_file is None:
        return {"ok": False, "reason": f"can't find {failure['test_id']}"}
    test_text = test_file.read_text()[:6000]
    # Crude heuristic to find the implicated source file: try to find import lines
    src_candidates: list[Path] = []
    for m in re.finditer(r"^from\s+([\w.]+)\s+import", test_text, re.MULTILINE):
        mod = m.group(1).replace(".", "/")
        for ext in (".py", "/__init__.py"):
            candidate = ROOT / (mod + ext)
            if candidate.exists() and candidate not in src_candidates:
                src_candidates.append(candidate)
    src_text = ""
    if src_candidates:
        src_text = f"--- {src_candidates[0]}\n" + src_candidates[0].read_text()[:6000]

    user_block = (
        f"Failing test: {failure['test_id']}\n"
        f"Error: {failure['error']}\n\n"
        f"--- {test_file}\n{test_text}\n\n"
        f"{src_text}"
    )

    try:
        raw = planner.llm.chat(
            planner.model,
            [
                {"role": "system", "content": REPAIR_SYSTEM},
                {"role": "user", "content": user_block},
            ],
            temperature=0.0, num_ctx=8192, format_json=True,
        )
    except Exception as e:
        return {"ok": False, "reason": f"planner call failed: {e}"}

    try:
        data = json.loads(raw)
    except Exception:
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if not m:
            return {"ok": False, "reason": "unparseable LLM reply"}
        try:
            data = json.loads(m.group(0))
        except Exception:
            return {"ok": False, "reason": "unparseable LLM reply"}

    return {"ok": True, "proposal": data, "test_id": failure["test_id"]}


def write_proposal(prop: dict) -> Path:
    PROPOSALS_DIR.mkdir(parents=True, exist_ok=True)
    pid = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = PROPOSALS_DIR / f"repair-{pid}.json"
    path.write_text(json.dumps(prop, indent=2))
    return path


class SelfRepairAgent(Agent):
    name = "self_repair"

    def run(self, user_text: str, recent, recalled) -> AgentResult:
        log.info("self-repair: running pytest…")
        all_pass, _output, failures = _run_pytest()
        if all_pass:
            return AgentResult(
                direct_answer="All tests pass, the owner. Nothing to repair.",
                facts=["self-repair: 0 failures"],
            )

        if self.planner is None:
            return AgentResult(direct_answer=(
                f"{len(failures)} test(s) failing, but I can't propose patches "
                "without a planner LLM."
            ))

        proposals: list[dict] = []
        for f in failures[:5]:  # cap to 5 per run
            log.info("self-repair: proposing fix for %s", f["test_id"])
            p = _propose_one(f, self.planner)
            if p.get("ok"):
                proposals.append(p)
            else:
                proposals.append({"ok": False, "test_id": f["test_id"], "reason": p.get("reason")})

        path = write_proposal({
            "ts": datetime.now().isoformat(timespec="seconds"),
            "failures": failures,
            "proposals": proposals,
        })

        # Macos notification so the owner knows there's something to review
        try:
            from tools.osbridge import notify
            notify("KIAN — repair proposals ready",
                    f"{len(failures)} failing test(s). Review: {path.name}")
        except Exception:
            pass

        # Build a compact reply
        lines = [
            f"Hey the owner — {len(failures)} test(s) failing.",
            f"I drafted patches (PROPOSED ONLY, not applied) at: {path}",
            "",
            "Summary:",
        ]
        for p in proposals[:5]:
            if p.get("ok"):
                prop = p["proposal"]
                lines.append(f"  • {p['test_id']}: {prop.get('summary', '(no summary)')[:120]}"
                              f"  conf={prop.get('confidence', 0)}")
            else:
                lines.append(f"  • {p.get('test_id', '?')}: couldn't propose — {p.get('reason')}")
        lines.append("")
        lines.append("To accept and apply: python kian.py apply-repair "
                      f"{path.stem.replace('repair-', '')}")

        return AgentResult(
            direct_answer="\n".join(lines),
            facts=[f"self-repair: {len(failures)} failures, {sum(1 for p in proposals if p.get('ok'))} proposals"],
        )
