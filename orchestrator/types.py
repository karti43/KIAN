"""kian/orchestrator/types.py — unified AgentResult contract."""
from __future__ import annotations
from dataclasses import dataclass, field


@dataclass
class AgentResult:
    """
    Every agent.run() returns one of these.
    Only direct_answer is required — everything else defaults to empty.
    """
    direct_answer: str
    urls: list        = field(default_factory=list)
    tool_context: dict = field(default_factory=dict)
    actions: list     = field(default_factory=list)
    metadata: dict    = field(default_factory=dict)
    recall_text: str  = ""
    error: str        = ""

    @property
    def ok(self) -> bool:
        return self.error == ""
