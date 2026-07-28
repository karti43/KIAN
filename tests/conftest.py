"""Shared pytest fixtures for the KIAN test suite.

Three flavors of data:
- temp_db_path: empty SQLite that lives in a tmpdir, written by tests freely
- real_db_path: the user's actual data/kian.db, READ-ONLY (skip if missing)
- example_resume / real_resume: load resume.example.json or resume.json
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

# Add project root to sys.path so `import orchestrator`, `import memory` work
ROOT = Path(__file__).parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# ── Paths ─────────────────────────────────────────────────────────────────


@pytest.fixture
def temp_db_path(tmp_path):
    """A fresh, empty SQLite DB path the test owns completely."""
    return str(tmp_path / "test_kian.db")


@pytest.fixture
def real_db_path():
    """Read-only path to the user's actual DB. Skips if missing."""
    p = ROOT / "data" / "kian.db"
    if not p.exists():
        pytest.skip("no real kian.db present")
    return str(p)


@pytest.fixture
def example_resume():
    """The shipped example resume — always present."""
    p = ROOT / "data" / "resume.example.json"
    return json.loads(p.read_text())


@pytest.fixture
def real_resume():
    """User's actual resume. Falls back to example if missing."""
    real = ROOT / "data" / "resume.json"
    if real.exists():
        return json.loads(real.read_text())
    return json.loads((ROOT / "data" / "resume.example.json").read_text())


# ── Mock Ollama / LLM ─────────────────────────────────────────────────────


class FakeLLM:
    """In-memory stand-in for OllamaClient. Records calls + returns canned replies."""

    def __init__(self, chat_reply: str = "OK", generate_reply: str = "OK"):
        self.chat_reply = chat_reply
        self.generate_reply = generate_reply
        self.calls: list[dict] = []
        self.ping_ok = True

    def chat(self, model, messages, **kwargs):
        self.calls.append({"op": "chat", "model": model, "messages": messages, **kwargs})
        reply = self.chat_reply
        if callable(reply):
            return reply(model=model, messages=messages, **kwargs)
        return reply

    def generate(self, model, prompt, **kwargs):
        self.calls.append({"op": "generate", "model": model, "prompt": prompt, **kwargs})
        reply = self.generate_reply
        if callable(reply):
            return reply(model=model, prompt=prompt, **kwargs)
        return reply

    def ping(self):
        return self.ping_ok

    def list_models(self):
        return ["llama3.2:3b", "qwen2.5:3b-instruct", "qwen2.5:7b-instruct"]


@pytest.fixture
def fake_llm():
    return FakeLLM()


# ── Config helpers ────────────────────────────────────────────────────────


@pytest.fixture
def base_config(temp_db_path, tmp_path):
    """A minimal but complete config dict matching config.yaml shape."""
    return {
        "paths": {
            "data_dir": str(tmp_path / "data"),
            "db_file": temp_db_path,
            "logs_dir": str(tmp_path / "logs"),
        },
        "models": {
            "router": "llama3.2:3b",
            "planner": "qwen2.5:3b-instruct",
            "planner_telugu": "qwen2.5:7b-instruct",
            "embedder": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        },
        "ollama": {
            "host": "http://127.0.0.1:11434",
            "timeout_seconds": 60,
            "router_temperature": 0.0,
            "planner_temperature": 0.3,
            "num_ctx": 4096,
            "telugu_keep_alive": "0s",
        },
        "memory": {"recall_k": 5, "recall_min_score": 0.25, "recent_window": 6},
        "agents": {"enabled": ["research", "actions", "scheduler", "forms"]},
        "server": {"host": "127.0.0.1", "port": 8765},
        "logging": {"level": "WARNING"},
    }


# ── Ollama-reachable check (auto-skip) ────────────────────────────────────


def _ollama_reachable() -> bool:
    try:
        import requests
        r = requests.get("http://127.0.0.1:11434/api/tags", timeout=2)
        return r.status_code == 200
    except Exception:
        return False


@pytest.fixture
def ollama_available():
    if not _ollama_reachable():
        pytest.skip("Ollama not running on 127.0.0.1:11434")
    return True


# ── Quiet logging for tests ────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _quiet_logs(caplog):
    import logging
    logging.getLogger("kian").setLevel(logging.CRITICAL)
    for name in ("httpx", "httpcore", "urllib3", "sentence_transformers",
                  "huggingface_hub", "transformers", "filelock"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    yield
