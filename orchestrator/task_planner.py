from __future__ import annotations

"""Multi-agent task execution — the thing that makes KIAN more than a chatbot.

A "brief" like *"scrape the latest AI news and draft a LinkedIn post about it"*
is decomposed by the planner LLM into an ordered list of steps, each assigned to
one agent. The steps run in sequence and — crucially — each step receives the
previous steps' output as context, so the agents are connected to one another
rather than working in isolation.

    brief ──▶ PLAN (LLM) ──▶ [step→agent, step→agent, …] ──▶ run each ──▶ synthesis

Every phase emits events to the live dashboard bus.
"""

import json
import logging
import re
from typing import TYPE_CHECKING

from .events import bus

if TYPE_CHECKING:
    from .core import Orchestrator

log = logging.getLogger("kian.task")

# Connectors / phrasings that signal a multi-step brief.
_CONNECTORS = (" and then ", " then ", ", then", " after that", " and also ",
               " followed by ", "; ")
_PREFIXES = ("task:", "do these", "do all", "plan and", "take over",
             "handle my", "manage my", "for me:")
_ACTION_VERBS = ("scrape", "post", "draft", "find", "search", "email", "send",
                 "summarize", "summarise", "review", "apply", "write", "create",
                 "open", "check", "tailor", "compile", "gather", "research",
                 "schedule", "log", "compose", "look up", "generate")


def is_multistep(text: str) -> bool:
    """Heuristic: does this brief warrant multi-agent decomposition?"""
    t = text.lower().strip()
    if any(t.startswith(p) for p in _PREFIXES):
        return True
    if any(c in t for c in _CONNECTORS):
        return True
    # Two+ distinct action verbs joined by "and" → likely multi-step.
    if " and " in t:
        verbs = {v for v in _ACTION_VERBS if re.search(rf"\b{re.escape(v)}\b", t)}
        if len(verbs) >= 2:
            return True
    return False


_PLAN_SYSTEM = """You are KIAN's task planner. Break the user's request into an
ordered list of concrete steps, each handled by ONE agent. Keep it minimal — use
as few steps as truly needed (1-5). Each step's instruction should be
self-contained and reference "the previous result" when it depends on an earlier
step's output.

Available agents:
- research: web lookup + summary
- deep_research: multi-round investigation / report
- social: draft posts/captions in the user's voice
- email_draft: compose a Gmail draft (needs a recipient address)
- jobs: search jobs via the kian-jobs pipeline
- calendar: read upcoming macOS Calendar events
- health: log or recall health stats
- journal: log a reflection
- finance: money / markets
- actions: open URLs or Mac apps
- scheduler: create a recurring/scheduled task
- chat: reason, summarize, or write using the previous results (no tool)

STRICT RULES:
- Include ONLY steps the user explicitly asked for. Do NOT add extra steps like
  logging, journaling, opening apps, or checking the calendar unless the user
  clearly requested them.
- Prefer the fewest steps. Most briefs are 2 steps.
- Only use email_draft if the user gave a recipient email address.

Example brief: "scrape the latest AI news and draft a linkedin post about it"
Correct plan:
{"steps":[
  {"agent":"research","instruction":"Find the latest AI news from this week"},
  {"agent":"social","instruction":"Draft a LinkedIn post summarizing the previous result"}
]}

Return STRICT JSON only, no prose:
{"steps":[{"agent":"<agent>","instruction":"<what to do>"}, ...]}"""


class TaskPlanner:
    def __init__(self, orchestrator: "Orchestrator"):
        self.orch = orchestrator

    def plan(self, brief: str) -> list[dict]:
        """Ask the planner LLM for an ordered agent plan. Falls back to a
        single chat step on any failure."""
        try:
            raw = self.orch.llm.chat(
                self.orch.planner.model,
                [{"role": "system", "content": _PLAN_SYSTEM},
                 {"role": "user", "content": brief.strip()}],
                temperature=0.1,
                num_ctx=4096,
                format_json=True,
            )
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            obj = json.loads(m.group(0) if m else raw)
            steps = obj.get("steps", [])
            clean = []
            valid = set(self.orch.agents.keys()) | {"chat"}
            for s in steps[:6]:
                agent = str(s.get("agent", "chat")).strip().lower()
                instr = str(s.get("instruction", "")).strip()
                if not instr:
                    continue
                if agent not in valid:
                    agent = "chat"
                clean.append({"agent": agent, "instruction": instr})
            return clean or [{"agent": "chat", "instruction": brief}]
        except Exception as e:
            log.warning("plan failed (%s); single-step fallback", e)
            return [{"agent": "chat", "instruction": brief}]

    def run(self, brief: str) -> dict:
        """Plan, then execute each step with prior results threaded through."""
        steps = self.plan(brief)
        bus.emit("task", f"Plan: {len(steps)} step(s)",
                 plan=[f"{s['agent']}: {s['instruction'][:60]}" for s in steps])
        log.info("task plan (%d steps): %s", len(steps),
                 " | ".join(f"{s['agent']}→{s['instruction'][:40]}" for s in steps))

        prior = ""             # accumulated context handed to the next step
        blocks: list[str] = []
        for i, step in enumerate(steps, 1):
            agent_name, instr = step["agent"], step["instruction"]
            bus.emit("agent", f"Step {i}/{len(steps)}: {agent_name}",
                     phase="start", agent=agent_name, step=i)
            ctx = f"Results so far:\n{prior}" if prior else None
            try:
                out = self._run_step(agent_name, instr, ctx)
            except Exception as e:
                log.exception("step %d (%s) failed", i, agent_name)
                out = f"(step failed: {e})"
            bus.emit("agent", f"Step {i} done ({agent_name})", phase="done", agent=agent_name)
            blocks.append(f"**{i}. {agent_name}** — {instr}\n{out}")
            prior = (prior + f"\n\n[{agent_name}] {out}").strip()[-4000:]

        answer = "🧩 **Task complete** — " + f"{len(steps)} step(s):\n\n" + "\n\n".join(blocks)
        bus.emit("answer", "Task complete", steps=len(steps))
        return {"route": "task", "answer": answer,
                "plan": steps}

    def _run_step(self, agent_name: str, instruction: str, ctx: str | None) -> str:
        """Execute one step and return its text output."""
        recent = self.orch.memory.recent(n=self.orch.config["memory"]["recent_window"])
        agent = self.orch.agents.get(agent_name)
        if agent is not None:
            # Give dependent agents the prior context by appending it to the
            # instruction (agents take a single text arg).
            text = instruction if not ctx else f"{instruction}\n\n{ctx}"
            result = agent.run(text, recent=recent, recalled=[])
            if getattr(result, "direct_answer", ""):
                return result.direct_answer
            tool_context = getattr(result, "tool_context", None)
            return self.orch.planner.answer(
                instruction, recent=recent, recalled=[],
                tool_context=tool_context or ctx,
                lang_pref=dict(self.orch.lang_pref),
            )
        # chat / reasoning step — use the planner with prior results as context.
        return self.orch.planner.answer(
            instruction, recent=recent, recalled=[],
            tool_context=ctx, lang_pref=dict(self.orch.lang_pref),
        )
