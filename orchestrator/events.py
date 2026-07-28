from __future__ import annotations

"""In-memory event bus that powers KIAN's live dashboard.

Everything the orchestrator and agents do is emitted here as a lightweight
event (a route decision, an agent starting, a turn finishing) plus every
`kian.*` log record. The web layer exposes a `snapshot(since=id)` poll so the
browser can show a live activity feed and streaming logs without any external
infrastructure — this stays true to KIAN's local-only design.

Thread-safe: uvicorn serves requests on worker threads while `orch.handle`
runs synchronously, so all access is guarded by a single lock.
"""

import logging
import threading
import time
from collections import deque
from typing import Any, Deque, Dict, List, Optional

_MAX_EVENTS = 1000


class EventBus:
    def __init__(self, maxlen: int = _MAX_EVENTS) -> None:
        self._events: Deque[Dict[str, Any]] = deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self._seq = 0
        # What KIAN is doing *right now* (set on turn start, cleared on done).
        self.current: Optional[Dict[str, Any]] = None

    def emit(self, kind: str, message: str = "", **data: Any) -> Dict[str, Any]:
        """Record an event. `kind` is one of: turn, route, agent, chain, log,
        answer, error, system."""
        with self._lock:
            self._seq += 1
            ev = {
                "id": self._seq,
                "ts": time.time(),
                "kind": kind,
                "message": message,
                **data,
            }
            self._events.append(ev)
            # Track live "current work" state.
            if kind == "turn" and data.get("phase") == "start":
                self.current = {"text": data.get("text", ""), "ts": ev["ts"],
                                "route": None, "agent": None}
            elif kind == "route" and self.current is not None:
                self.current["route"] = data.get("route")
            elif kind == "agent" and data.get("phase") == "start" and self.current is not None:
                self.current["agent"] = data.get("agent")
            elif kind == "turn" and data.get("phase") == "done":
                self.current = None
            return ev

    def snapshot(self, since: int = 0, limit: int = 300) -> List[Dict[str, Any]]:
        """Return events with id > since (chronological)."""
        with self._lock:
            evs = [e for e in self._events if e["id"] > since]
        return evs[-limit:]

    def latest_id(self) -> int:
        with self._lock:
            return self._seq

    def current_work(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            return dict(self.current) if self.current else None


# Singleton — imported everywhere.
bus = EventBus()


class BusLogHandler(logging.Handler):
    """Feeds `kian.*` log records into the event bus so the dashboard's log
    stream is the real application log, live."""

    def emit(self, record: logging.LogRecord) -> None:  # noqa: D401
        try:
            bus.emit(
                "log",
                record.getMessage(),
                level=record.levelname,
                logger=record.name,
            )
        except Exception:
            pass
