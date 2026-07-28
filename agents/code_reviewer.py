from __future__ import annotations

"""Code reviewer agent — reads a git diff and lists issues / suggestions.

Routes:
  "review the diff"                       → diff of current branch vs main
  "review changes in <path>"              → diff in that repo
  "review last commit"                    → HEAD vs HEAD~1
"""

import logging
import re
import subprocess
from pathlib import Path

from .base import Agent, AgentResult

log = logging.getLogger("kian.agents.code_reviewer")


def _git_diff(repo: Path, against: str = "main") -> tuple[bool, str]:
    """Get the diff against `against`. Falls back to HEAD~1 if branch missing."""
    if not (repo / ".git").exists():
        return False, f"not a git repo: {repo}"
    candidates = [against, "master", "HEAD~1"]
    for ref in candidates:
        try:
            r = subprocess.run(
                ["git", "-C", str(repo), "diff", ref, "--unified=2"],
                capture_output=True, text=True, timeout=20,
            )
            if r.returncode == 0 and r.stdout.strip():
                return True, r.stdout
        except (subprocess.SubprocessError, OSError):
            continue
    return False, "no diff vs main/master/HEAD~1"


def _extract_repo_path(text: str) -> Path:
    """Pull out a path from the user's message; default to KIAN."""
    # explicit path
    m = re.search(r"(~?/[\w./\-\s]+)", text)
    if m:
        p = Path(m.group(1).strip()).expanduser()
        if p.exists():
            return p
    # named project under ~/Documents/projects/
    m = re.search(r"\bproject\s+([\w\-]+)", text, re.IGNORECASE)
    if m:
        p = Path.home() / "Documents" / "projects" / m.group(1)
        if p.exists():
            return p
    # default — KIAN itself
    return Path.home() / "KIAN"


REVIEW_SYSTEM = (
    "You are a code reviewer for the owner. Look at the diff below and give "
    "5-or-fewer concrete findings, ordered by importance. Each finding: file + "
    "line range (best estimate), one-line summary, why it matters, suggested "
    "fix. Skip nits. If the diff is fine, say so plainly."
)


class CodeReviewerAgent(Agent):
    name = "code_reviewer"

    def run(self, user_text: str, recent, recalled) -> AgentResult:
        repo = _extract_repo_path(user_text)
        if not repo.exists():
            return AgentResult(direct_answer=(
                f"No repo at {repo}. Try 'review the diff in /path/to/repo' "
                "or 'review project foo' (looks under ~/Documents/projects/foo)."
            ))

        ok, diff = _git_diff(repo)
        if not ok:
            return AgentResult(direct_answer=f"Can't get a diff for {repo}: {diff}")

        # Trim if huge — planner can't see the whole world
        if len(diff) > 12000:
            diff = diff[:12000] + "\n\n... [diff truncated to 12000 chars]"

        if self.planner is None:
            return AgentResult(direct_answer="planner not available — can't review")

        try:
            review = self.planner.llm.chat(
                self.planner.model,
                [
                    {"role": "system", "content": REVIEW_SYSTEM},
                    {"role": "user", "content": f"Repo: {repo}\n\n```diff\n{diff}\n```"},
                ],
                temperature=0.2,
                num_ctx=8192,
            )
        except Exception as e:
            log.warning("review LLM call failed: %s", e)
            return AgentResult(direct_answer=f"Review crashed: {e}")

        return AgentResult(
            direct_answer=f"Review of {repo} ({len(diff)} chars of diff):\n\n{review}",
            facts=[f"Reviewed diff at {repo}"],
        )
