from __future__ import annotations

import json
import re
from typing import Iterable, Optional

import requests

# DeepSeek-R1 and other reasoning models emit their chain-of-thought wrapped in
# <think>...</think> before the real answer. It must never reach the user or a
# JSON parser. Stripping is harmless for non-reasoning models (no tags present).
_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL | re.IGNORECASE)
# Also handle a dangling/unclosed <think> (truncated output): drop everything
# up to the last </think>, or the whole leading think stub if never closed.
_OPEN_THINK_RE = re.compile(r"^\s*<think>.*", re.DOTALL | re.IGNORECASE)


def strip_think(text: str) -> str:
    """Remove reasoning-model <think> blocks, returning just the answer."""
    if not text or "<think>" not in text.lower():
        return text
    cleaned = _THINK_RE.sub("", text)
    # If an unclosed <think> remains (generation cut off mid-thought), drop it.
    if "<think>" in cleaned.lower() and "</think>" not in cleaned.lower():
        cleaned = _OPEN_THINK_RE.sub("", cleaned)
    return cleaned.strip()


class OllamaClient:
    def __init__(self, host: str, timeout: int = 120):
        self.host = host.rstrip("/")
        self.timeout = timeout

    def chat(
        self,
        model: str,
        messages: list[dict],
        temperature: float = 0.2,
        num_ctx: int = 4096,
        format_json: bool = False,
        stop: Optional[list[str]] = None,
        keep_alive: Optional[str] = None,
    ) -> str:
        """Call /api/chat.

        keep_alive: tells Ollama how long to keep the model resident after
        this call. Pass "0s" to unload immediately (use for big on-demand
        models so they don't stay in RAM). Pass None to use Ollama's default
        (5 minutes). Pass "-1" to keep loaded indefinitely.
        """
        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature, "num_ctx": num_ctx},
        }
        if format_json:
            payload["format"] = "json"
        if stop:
            payload["options"]["stop"] = stop
        if keep_alive is not None:
            payload["keep_alive"] = keep_alive
        r = requests.post(f"{self.host}/api/chat", json=payload, timeout=self.timeout)
        r.raise_for_status()
        data = r.json()
        return strip_think(data.get("message", {}).get("content", "").strip())

    def generate(self, model: str, prompt: str, temperature: float = 0.2, num_ctx: int = 4096) -> str:
        payload = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": temperature, "num_ctx": num_ctx},
        }
        r = requests.post(f"{self.host}/api/generate", json=payload, timeout=self.timeout)
        r.raise_for_status()
        return strip_think(r.json().get("response", "").strip())

    def chat_stream(self, model: str, messages: list[dict], temperature: float = 0.2, num_ctx: int = 4096) -> Iterable[str]:
        payload = {
            "model": model,
            "messages": messages,
            "stream": True,
            "options": {"temperature": temperature, "num_ctx": num_ctx},
        }
        # Suppress reasoning tokens: don't stream anything until we've passed the
        # closing </think>. Small buffer handles the tag arriving split across
        # tokens. Models with no <think> stream normally after the first token.
        with requests.post(f"{self.host}/api/chat", json=payload, stream=True, timeout=self.timeout) as r:
            r.raise_for_status()
            buf = ""
            in_think = False
            decided = False  # have we determined whether this output has a think block?
            for line in r.iter_lines():
                if not line:
                    continue
                obj = json.loads(line)
                token = obj.get("message", {}).get("content", "")
                if token:
                    if not decided:
                        buf += token
                        low = buf.lstrip().lower()
                        if low.startswith("<think>"):
                            in_think = True
                            decided = True
                            buf = ""
                        elif len(buf) >= 8 or not "<think>".startswith(low[:7]):
                            # enough seen to rule out a leading <think>
                            decided = True
                            yield buf
                            buf = ""
                    elif in_think:
                        buf += token
                        idx = buf.lower().find("</think>")
                        if idx != -1:
                            in_think = False
                            tail = buf[idx + len("</think>"):]
                            buf = ""
                            if tail.strip():
                                yield tail.lstrip()
                    else:
                        yield token
                if obj.get("done"):
                    if not decided and buf:
                        yield buf
                    break

    def ping(self) -> bool:
        try:
            r = requests.get(f"{self.host}/api/tags", timeout=5)
            return r.status_code == 200
        except requests.RequestException:
            return False

    def list_models(self) -> list[str]:
        r = requests.get(f"{self.host}/api/tags", timeout=10)
        r.raise_for_status()
        return [m["name"] for m in r.json().get("models", [])]
