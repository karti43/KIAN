from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Callable, Optional

import numpy as np

# Split into three phases so upgrades work:
#   1. SCHEMA_TABLES creates tables only (CREATE TABLE IF NOT EXISTS — no-op
#      on existing DBs, including ones missing newer columns).
#   2. _migrate() then ALTERs older tables to add columns we've since added.
#   3. SCHEMA_INDEXES runs last, so any index that references a newly-added
#      column (like session_id) sees it already exists.
SCHEMA_TABLES = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    session_id TEXT,
    meta TEXT
);

CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    embedding BLOB,
    meta TEXT
);
"""

SCHEMA_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_messages_ts ON messages(ts);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);
CREATE INDEX IF NOT EXISTS idx_facts_kind ON facts(kind);
"""


def _migrate(conn: sqlite3.Connection) -> None:
    """Idempotent schema upgrades — adds columns to pre-existing DBs."""
    cur = conn.execute("PRAGMA table_info(messages)")
    cols = {row[1] for row in cur.fetchall()}
    if "session_id" not in cols:
        conn.execute("ALTER TABLE messages ADD COLUMN session_id TEXT")
        conn.commit()


class Memory:
    def __init__(
        self,
        db_path: str,
        embedder_factory: Optional[Callable[[], object]] = None,
        session_id: Optional[str] = None,
    ):
        """embedder_factory: zero-arg callable returning an embedder. Called lazily
        on first embed/recall so cold-start is fast.
        session_id: tag every message written this run; recent() defaults to
        filtering by this session so stale prior-session messages don't leak
        into the planner's context."""
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        # 1. Tables (no-op if exist) → 2. add columns to old schemas → 3. indexes
        self.conn.executescript(SCHEMA_TABLES)
        _migrate(self.conn)
        self.conn.executescript(SCHEMA_INDEXES)
        self.conn.commit()
        self._embedder_factory = embedder_factory
        self._embedder = None  # populated on first use
        self.session_id = session_id

    def _get_embedder(self):
        if self._embedder is None and self._embedder_factory is not None:
            self._embedder = self._embedder_factory()
        return self._embedder

    def _embed(self, text: str) -> Optional[np.ndarray]:
        embedder = self._get_embedder()
        if embedder is None:
            return None
        vec = embedder.encode([text], normalize_embeddings=True)[0]
        return vec.astype(np.float32)

    def add_message(self, role: str, content: str, meta: Optional[dict] = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO messages(ts, role, content, session_id, meta) VALUES(?,?,?,?,?)",
            (time.time(), role, content, self.session_id, json.dumps(meta or {})),
        )
        self.conn.commit()
        return cur.lastrowid

    def recent(self, n: int = 6, all_sessions: bool = False) -> list[dict]:
        """Return last N messages.

        Default: scoped to the current session_id so cross-session topics don't
        contaminate the planner's working context. Set all_sessions=True for a
        global view (useful for debugging/audits)."""
        if all_sessions or self.session_id is None:
            cur = self.conn.execute(
                "SELECT role, content, ts FROM messages ORDER BY id DESC LIMIT ?", (n,)
            )
        else:
            cur = self.conn.execute(
                "SELECT role, content, ts FROM messages WHERE session_id = ? "
                "ORDER BY id DESC LIMIT ?",
                (self.session_id, n),
            )
        rows = [dict(r) for r in cur.fetchall()]
        return list(reversed(rows))

    def recent_with_bridge(self, n: int = 6, bridge: int = 5,
                           max_age_hours: float = 48.0) -> list[dict]:
        """Current-session messages, PLUS a short tail of the most-recent prior
        session when this session is still fresh — so references like "make
        changes" / "that" resolve across the session boundary.

        Each bridged message is tagged {"prior": True} so the planner renders it
        as background ("Earlier") rather than live context. The bridge stops
        automatically once the current session has ≥ n of its own messages, and
        never reaches back further than max_age_hours (stale context is worse
        than none). This keeps every chat a NEW session while staying connected
        to the last one."""
        current = self.recent(n=n)  # current session only
        if len(current) >= n or self.session_id is None:
            return current  # session stands on its own now — no bridge needed
        row = self.conn.execute(
            "SELECT session_id, MAX(ts) AS last_ts FROM messages "
            "WHERE session_id IS NOT NULL AND session_id != ? "
            "GROUP BY session_id ORDER BY last_ts DESC LIMIT 1",
            (self.session_id,)).fetchone()
        if not row or (time.time() - row["last_ts"]) / 3600.0 > max_age_hours:
            return current
        cur = self.conn.execute(
            "SELECT role, content, ts FROM messages WHERE session_id = ? "
            "ORDER BY id DESC LIMIT ?", (row["session_id"], bridge))
        prior = [dict(r) for r in cur.fetchall()]
        for p in prior:
            p["prior"] = True
        prior.reverse()
        return prior + current

    def list_sessions(self, limit: int = 30) -> list[dict]:
        """Recent conversations, newest first: id, first user message (title),
        message count, last activity."""
        cur = self.conn.execute(
            "SELECT session_id, COUNT(*) n, MAX(ts) last_ts, MIN(ts) first_ts "
            "FROM messages WHERE session_id IS NOT NULL "
            "GROUP BY session_id ORDER BY last_ts DESC LIMIT ?", (limit,))
        out = []
        for r in cur.fetchall():
            sid = r["session_id"]
            title_row = self.conn.execute(
                "SELECT content FROM messages WHERE session_id=? AND role='user' "
                "ORDER BY id ASC LIMIT 1", (sid,)).fetchone()
            title = (title_row["content"] if title_row else "(no messages)")[:60]
            out.append({"session_id": sid, "count": r["n"],
                        "last_ts": r["last_ts"], "title": title})
        return out

    def session_messages(self, session_id: str, limit: int = 200) -> list[dict]:
        cur = self.conn.execute(
            "SELECT role, content, ts, meta FROM messages WHERE session_id=? "
            "ORDER BY id ASC LIMIT ?", (session_id, limit))
        return [dict(r) for r in cur.fetchall()]

    def clear(self, all_sessions: bool = False) -> int:
        """Delete conversation messages. Default: only the current session.
        Returns the number of rows removed. Facts (long-term memory) are kept."""
        if all_sessions or self.session_id is None:
            cur = self.conn.execute("DELETE FROM messages")
        else:
            cur = self.conn.execute("DELETE FROM messages WHERE session_id = ?",
                                    (self.session_id,))
        self.conn.commit()
        return cur.rowcount

    def add_fact(self, kind: str, text: str, meta: Optional[dict] = None) -> int:
        emb = self._embed(text)
        emb_blob = emb.tobytes() if emb is not None else None
        cur = self.conn.execute(
            "INSERT INTO facts(ts, kind, text, embedding, meta) VALUES(?,?,?,?,?)",
            (time.time(), kind, text, emb_blob, json.dumps(meta or {})),
        )
        self.conn.commit()
        return cur.lastrowid

    def recall(self, query: str, k: int = 5, min_score: float = 0.25) -> list[dict]:
        # Cheap pre-check: skip embedder load if there's nothing to recall against
        row = self.conn.execute(
            "SELECT 1 FROM facts WHERE embedding IS NOT NULL LIMIT 1"
        ).fetchone()
        if row is None:
            return []
        q_vec = self._embed(query)
        if q_vec is None:
            return []
        cur = self.conn.execute(
            "SELECT id, kind, text, embedding, ts, meta FROM facts WHERE embedding IS NOT NULL"
        )
        scored = []
        for row in cur.fetchall():
            vec = np.frombuffer(row["embedding"], dtype=np.float32)
            if vec.shape != q_vec.shape:
                continue
            score = float(np.dot(q_vec, vec))
            if score >= min_score:
                scored.append((score, dict(row)))
        scored.sort(key=lambda x: x[0], reverse=True)
        results = []
        for score, row in scored[:k]:
            row.pop("embedding", None)
            row["score"] = round(score, 3)
            results.append(row)
        return results

    def close(self):
        self.conn.close()
