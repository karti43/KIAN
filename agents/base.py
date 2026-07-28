from typing import List, Dict, Any

class AgentResult:
    """The standard response format for all KIAN agents.
    
    Extremely resilient: treats all parameters as optional with safe defaults 
    and dynamically captures any custom keyword arguments passed by specialized agents.
    """
    def __init__(
        self,
        direct_answer: str = "",
        facts: List[str] = None,
        tool_context: Dict[str, Any] = None,
        urls: List[str] = None,
        **kwargs
    ):
        self.direct_answer = direct_answer
        self.facts = facts if facts is not None else []
        self.tool_context = tool_context if tool_context is not None else {}
        # The orchestrator always reads result.urls (for its compound
        # research→open/apply chaining), so every AgentResult must expose it —
        # even agents that never surface links. Defaulting here keeps every
        # agent working instead of crashing with AttributeError.
        self.urls = urls if urls is not None else []

        # Dynamically attach any custom fields (e.g., 'listings')
        # that individual agents return to the orchestrator
        for key, value in kwargs.items():
            setattr(self, key, value)


class Agent:
    """The base class that all KIAN execution agents inherit from."""
    name: str = "base"

    def __init__(self, llm=None, planner=None):
        """
        Initialize the agent with access to the core engine.
        Allows agents to perform their own LLM calls or planning if needed.
        """
        self.llm = llm
        self.planner = planner

    def run(self, user_text: str, recent: List[Dict[str, Any]], recalled: List[Dict[str, Any]]) -> AgentResult:
        raise NotImplementedError("Agents must implement the run method.")