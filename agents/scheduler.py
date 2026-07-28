from __future__ import annotations

import re

from tools.scheduler import (
    create_schedule,
    describe_internal,
    describe_schedule,
    extract_schedule_and_prompt,
    label_from_prompt,
    list_schedules,
    remove_schedule,
)

from .base import Agent, AgentResult


_LIST_TRIGGERS = (
    "list schedules", "list my schedules", "show schedules", "show my schedules",
    "what is scheduled", "what's scheduled", "what schedules", "my schedules",
)
_BULK_DELETE_VERBS = ("delete", "remove", "cancel", "clear", "wipe", "kill", "drop")


def _is_bulk_delete(text: str) -> bool:
    """'delete all', 'remove all tasks', 'cancel everything' etc."""
    t = text.lower()
    if not any(v in t for v in _BULK_DELETE_VERBS):
        return False
    words = set(t.split())
    return bool(words & {"all", "everything", "every"})


_DELETE_RE = re.compile(
    r"(?:delete|remove|cancel|stop|kill|unschedule|drop)\s+(?:schedule\s+|the\s+)?([a-z0-9\-_.]+)",
    re.IGNORECASE,
)


class SchedulerAgent(Agent):
    name = "scheduler"

    def run(self, user_text: str, recent, recalled) -> AgentResult:
        t = user_text.lower().strip()

        # --- list ---
        if any(trig in t for trig in _LIST_TRIGGERS):
            scheds = list_schedules()
            if not scheds:
                return AgentResult(direct_answer="No scheduled tasks yet. Try: 'every weekday at 9am, check ML jobs in NYC'")
            lines = ["Scheduled tasks:"]
            for s in scheds:
                lines.append(f"  • {s['label']} — {describe_schedule(s)} — {s['prompt']!r}")
            return AgentResult(direct_answer="\n".join(lines))

        # --- bulk delete (must come before single-delete regex) ---
        if _is_bulk_delete(user_text):
            scheds = list_schedules()
            if not scheds:
                return AgentResult(direct_answer="No schedules to delete.")
            removed, failed = [], []
            for s in scheds:
                (removed if remove_schedule(s["label"]) else failed).append(s["label"])
            lines = [f"Removed {len(removed)} schedule(s):"]
            lines.extend(f"  ✓ {l}" for l in removed)
            if failed:
                lines.append("Failed:")
                lines.extend(f"  ✗ {l}" for l in failed)
            return AgentResult(
                direct_answer="\n".join(lines),
                facts=[f"Bulk-removed {len(removed)} scheduled tasks"],
            )

        # --- single delete ---
        m = _DELETE_RE.search(t)
        if m:
            label = m.group(1)
            # Skip false positives like "delete schedule" with no label
            if label in ("schedule", "schedules", "task", "tasks", "all", "everything"):
                return AgentResult(
                    direct_answer=(
                        "Which one? Try 'list schedules' to see names, then "
                        "'delete schedule <name>' — or 'delete all schedules' to clear them all."
                    )
                )
            if remove_schedule(label):
                return AgentResult(
                    direct_answer=f"Removed schedule '{label}'.",
                    facts=[f"Removed scheduled task: {label}"],
                )
            return AgentResult(
                direct_answer=f"No schedule named '{label}'. Try 'list schedules' to see what's there."
            )

        # --- create ---
        sched, prompt = extract_schedule_and_prompt(user_text)
        if not sched:
            return AgentResult(direct_answer=(
                "I couldn't parse a schedule. Patterns I understand:\n"
                "  • 'every weekday at 9am, <task>'\n"
                "  • 'every monday at 3pm, <task>'\n"
                "  • 'daily at 8am, <task>'\n"
                "  • 'every 30 minutes, <task>'\n"
                "  • 'in 2 hours, <task>'\n"
                "  • 'tomorrow at 5pm, <task>'\n"
                "Also: 'list schedules', 'delete schedule <name>'."
            ))
        if not prompt:
            return AgentResult(direct_answer=(
                "I got the schedule but not the task. Say what to run, e.g. "
                "'every weekday at 9am, check ML job postings in NYC'"
            ))
        # Refuse literal placeholder text — common copy-paste mistake.
        if re.fullmatch(r"<[^>]+>|\{[^}]+\}|\[[^\]]+\]|\\+\s*,?\s*<[^>]+>",
                         prompt.strip()):
            return AgentResult(direct_answer=(
                f"That looks like placeholder text ({prompt!r}), not a real task. "
                f"Replace the brackets with what you actually want me to do, e.g.\n"
                f"  'every weekday at 9am, check ML jobs in NYC'"
            ))

        taken = {s["label"] for s in list_schedules()}
        label = label_from_prompt(prompt, taken)
        try:
            plist = create_schedule(label, prompt, sched)
        except Exception as e:
            return AgentResult(direct_answer=f"Failed to schedule: {e}")

        return AgentResult(
            direct_answer=(
                f"Scheduled '{label}': {describe_internal(sched)}\n"
                f"  Task: {prompt!r}\n"
                f"  Plist: {plist}\n"
                f"  Result will be notified via macOS notification when it runs."
            ),
            facts=[f"Scheduled task '{label}': {prompt}"],
        )
