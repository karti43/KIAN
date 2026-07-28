"""Tests for orchestrator/router.py — JSON parsing + fallback behavior."""
import pytest

from orchestrator.router import VALID_ROUTES, Router


class TestRouterParse:
    def test_valid_json(self):
        out = Router._parse('{"route": "research", "confidence": 0.9, "reason": "external lookup"}')
        assert out["route"] == "research"
        assert out["confidence"] == 0.9
        assert out["reason"] == "external lookup"

    def test_json_with_extra_prose(self):
        # Model sometimes adds explanation before JSON
        raw = 'Here is the routing: {"route": "actions", "confidence": 0.8, "reason": "open chrome"}'
        out = Router._parse(raw)
        assert out["route"] == "actions"

    def test_unparseable_returns_chat_fallback(self):
        out = Router._parse("just some text no json")
        assert out["route"] == "chat"
        assert out["confidence"] == 0.0

    def test_missing_fields_have_defaults(self):
        out = Router._parse('{"route": "chat"}')
        assert out["route"] == "chat"
        assert out["confidence"] == 0.5
        assert out["reason"] == ""

    def test_route_lowercased(self):
        out = Router._parse('{"route": "RESEARCH"}')
        assert out["route"] == "research"


class TestRouterRoute:
    def test_invalid_route_falls_back_to_chat(self, fake_llm):
        fake_llm.chat_reply = '{"route": "spaceship", "confidence": 1.0}'
        r = Router(fake_llm, "llama3.2:3b")
        out = r.route("hello")
        assert out["route"] == "chat"

    def test_valid_route_passes_through(self, fake_llm):
        fake_llm.chat_reply = '{"route": "research", "confidence": 0.9, "reason": "lookup"}'
        r = Router(fake_llm, "llama3.2:3b")
        out = r.route("what is the M2 chip")
        assert out["route"] == "research"

    def test_calls_with_format_json(self, fake_llm):
        fake_llm.chat_reply = '{"route": "chat"}'
        r = Router(fake_llm, "llama3.2:3b")
        r.route("hi")
        # Verify the chat call requested JSON format
        assert fake_llm.calls[0]["format_json"] is True


class TestValidRoutes:
    def test_all_expected_routes_present(self):
        expected = {"chat", "research", "deep_research", "finance", "projects",
                     "social", "actions", "scheduler", "forms", "jobs",
                     "calendar", "journal", "health", "code_reviewer",
                     "email_draft", "self_repair"}
        assert VALID_ROUTES == expected
