"""End-to-end orchestrator smoke tests.

These wire together router → memory → agent → planner with everything stubbed
(Ollama, network, browser). Verifies the full pipeline routes correctly,
chains compound intents, and writes memory in the expected shape.
"""
import json

import pytest

from agents.base import AgentResult
from memory.store import Memory
from orchestrator.core import Orchestrator
from orchestrator.planner import Planner
from orchestrator.router import Router


def _build_orchestrator(base_config, fake_llm, agents=None):
    """Construct an Orchestrator without going through __init__ (which would
    try to load a real embedder and check Ollama)."""
    o = Orchestrator.__new__(Orchestrator)
    o.config = base_config
    o.llm = fake_llm
    o.router = Router(fake_llm, base_config["models"]["router"])
    o.planner = Planner(
        fake_llm,
        base_config["models"]["planner"],
        telugu_model=base_config["models"]["planner_telugu"],
    )
    o._embedder_name = base_config["models"]["embedder"]
    o.session_id = "e2e-sess"
    o.memory = Memory(base_config["paths"]["db_file"], session_id="e2e-sess")
    o.agents = agents or {}
    o.lang_pref = {"lang": "en", "script": "native"}
    o.pending_email = None  # set in __init__, which __new__ bypasses
    return o


class TestBasicChatFlow:
    def test_chat_writes_both_messages(self, base_config, fake_llm):
        fake_llm.chat_reply = '{"route": "chat", "confidence": 0.9, "reason": "greeting"}'

        # Second call (planner) returns plain text
        chat_replies = iter([
            '{"route": "chat", "confidence": 0.9, "reason": "greeting"}',  # router
            "Hello! How can I help?",  # planner
        ])
        fake_llm.chat_reply = lambda **kw: next(chat_replies)

        o = _build_orchestrator(base_config, fake_llm)
        result = o.handle("yo kian")
        assert result["route"] == "chat"
        assert "Hello" in result["answer"]

        # Memory has both
        recent = o.memory.recent(all_sessions=True)
        roles = [m["role"] for m in recent]
        assert "user" in roles
        assert "assistant" in roles


class TestPreroutingTriggersScheduler:
    def test_scheduler_pattern_skips_router(self, base_config, fake_llm, mocker):
        # If preroute fires, router.chat() should NOT be called
        from agents.scheduler import SchedulerAgent

        # Mock the actual scheduler tool so no plist gets written
        mock_create = mocker.patch("agents.scheduler.create_schedule",
                                     return_value="/tmp/fake.plist")
        mocker.patch("agents.scheduler.list_schedules", return_value=[])

        sched = SchedulerAgent(llm=fake_llm, planner=None)
        o = _build_orchestrator(base_config, fake_llm, agents={"scheduler": sched})

        result = o.handle("every weekday at 9am, check ML jobs")
        assert result["route"] == "scheduler"
        # The schedule was actually created (the real contract)
        mock_create.assert_called_once()


class TestCompoundChain:
    def test_research_chains_to_actions(self, base_config, fake_llm, mocker):
        # 1) Fake the research agent so we don't hit network
        from agents.base import AgentResult, Agent

        class FakeResearch(Agent):
            name = "research"
            def run(self, user_text, recent, recalled):
                return AgentResult(
                    tool_context="Sources:\n- https://example.com/article",
                    urls=["https://example.com/article"],
                )

        # 2) Real actions agent but with mocked OS calls
        mock_chrome = mocker.patch("agents.actions.open_url_in_chrome", return_value=True)
        from agents.actions import ActionsAgent

        # 3) Planner returns a clean answer
        chat_replies = iter([
            "Here is the M2 chip summary."  # planner only — research is faked
        ])
        fake_llm.chat_reply = lambda **kw: next(chat_replies)

        o = _build_orchestrator(base_config, fake_llm, agents={
            "research": FakeResearch(llm=fake_llm, planner=None),
            "actions": ActionsAgent(llm=fake_llm, planner=None),
        })

        result = o.handle("find ML papers and open them in chrome")
        assert "actions" in result["route"]
        mock_chrome.assert_called_with("https://example.com/article")


class TestSafetyOllamaDown:
    def test_returns_friendly_error_when_ollama_down(self, base_config, fake_llm):
        fake_llm.ping_ok = False
        o = _build_orchestrator(base_config, fake_llm)
        result = o.handle("hello")
        assert result["route"] == "error"
        assert "ollama" in result["answer"].lower()


class TestLanguageStickiness:
    def test_telugu_directive_makes_next_turn_telugu(self, base_config, fake_llm):
        # turn 1: ask to switch
        # turn 2: short input — should still go to Telugu planner
        chat_replies = iter([
            # turn 1
            '{"route": "chat", "confidence": 0.9, "reason": "directive"}',  # router
            "సరే, తెలుగులో మాట్లాడుదాం",  # planner reply
            # turn 2
            '{"route": "chat", "confidence": 0.9, "reason": "chat"}',  # router
            "ఎలా ఉన్నారు?",  # planner reply
        ])
        fake_llm.chat_reply = lambda **kw: next(chat_replies)

        o = _build_orchestrator(base_config, fake_llm)
        o.handle("talk to me in telugu")
        assert o.lang_pref["lang"] == "te"

        o.handle("ok")
        # Sticky — should still be Telugu
        assert o.lang_pref["lang"] == "te"
