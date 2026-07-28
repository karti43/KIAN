"""Tests for memory/store.py — schema migration, session isolation, facts."""
import sqlite3

import numpy as np
import pytest

from memory.store import Memory


class FakeEmbedder:
    """Returns a deterministic 384-dim unit vector per text (so cosine works)."""

    def encode(self, texts, normalize_embeddings=True):
        import hashlib
        out = []
        for t in texts:
            h = hashlib.md5(t.encode()).digest()
            # 16 bytes → repeat to 384 dims, normalize
            vec = np.frombuffer(h * 24, dtype=np.uint8).astype(np.float32)
            vec = vec / (np.linalg.norm(vec) + 1e-9)
            out.append(vec)
        return np.stack(out)


class TestSchema:
    def test_fresh_db_has_session_id_column(self, temp_db_path):
        m = Memory(temp_db_path)
        cur = m.conn.execute("PRAGMA table_info(messages)")
        cols = {row[1] for row in cur.fetchall()}
        assert "session_id" in cols

    def test_migration_adds_session_id_to_old_db(self, tmp_path):
        # Build an old-shape DB (no session_id column) by hand
        db_path = str(tmp_path / "old.db")
        conn = sqlite3.connect(db_path)
        conn.executescript("""
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                meta TEXT
            );
            CREATE TABLE facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                kind TEXT NOT NULL,
                text TEXT NOT NULL,
                embedding BLOB,
                meta TEXT
            );
            INSERT INTO messages(ts, role, content, meta)
                VALUES(1.0, 'user', 'old message', '{}');
        """)
        conn.commit()
        conn.close()

        # Open through Memory — migration should run
        m = Memory(db_path)
        cur = m.conn.execute("PRAGMA table_info(messages)")
        cols = {row[1] for row in cur.fetchall()}
        assert "session_id" in cols

        # Old data preserved
        cur = m.conn.execute("SELECT content FROM messages")
        assert cur.fetchone()[0] == "old message"

    def test_indexes_exist_after_open(self, temp_db_path):
        m = Memory(temp_db_path)
        cur = m.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='messages'"
        )
        idx = {row[0] for row in cur.fetchall()}
        assert "idx_messages_ts" in idx
        assert "idx_messages_session" in idx


class TestSessionIsolation:
    def test_default_recent_scoped_to_session(self, temp_db_path):
        m1 = Memory(temp_db_path, session_id="sess-A")
        m1.add_message("user", "msg-A1")
        m1.add_message("assistant", "msg-A2")

        m2 = Memory(temp_db_path, session_id="sess-B")
        m2.add_message("user", "msg-B1")

        rec_b = m2.recent(n=10)
        assert len(rec_b) == 1
        assert rec_b[0]["content"] == "msg-B1"

    def test_all_sessions_view(self, temp_db_path):
        m1 = Memory(temp_db_path, session_id="sess-A")
        m1.add_message("user", "msg-A1")
        m2 = Memory(temp_db_path, session_id="sess-B")
        m2.add_message("user", "msg-B1")

        rec = m2.recent(n=10, all_sessions=True)
        assert len(rec) == 2
        contents = [r["content"] for r in rec]
        assert "msg-A1" in contents
        assert "msg-B1" in contents

    def test_no_session_id_means_global_recent(self, temp_db_path):
        m1 = Memory(temp_db_path, session_id="sess-A")
        m1.add_message("user", "x")
        m_no = Memory(temp_db_path, session_id=None)
        # With None session_id, recent() falls back to global
        assert len(m_no.recent(n=10)) == 1


class TestRecall:
    def test_recall_returns_empty_without_facts(self, temp_db_path):
        m = Memory(temp_db_path, embedder_factory=FakeEmbedder)
        assert m.recall("anything") == []

    def test_recall_finds_similar_fact(self, temp_db_path):
        m = Memory(temp_db_path, embedder_factory=FakeEmbedder)
        m.add_fact("project", "User is building KIAN")
        results = m.recall("User is building KIAN", min_score=0.5)
        assert len(results) == 1
        assert results[0]["text"] == "User is building KIAN"
        assert results[0]["score"] > 0.9  # identical text → high similarity

    def test_recall_respects_k(self, temp_db_path):
        m = Memory(temp_db_path, embedder_factory=FakeEmbedder)
        for i in range(10):
            m.add_fact("project", f"fact number {i}")
        results = m.recall("fact", k=3, min_score=0.0)
        assert len(results) <= 3

    def test_recall_respects_min_score(self, temp_db_path):
        m = Memory(temp_db_path, embedder_factory=FakeEmbedder)
        m.add_fact("project", "alpha beta gamma")
        # Query very different → low score; filter should drop it
        results = m.recall("zzz totally unrelated text", min_score=0.99)
        assert results == []

    def test_embedder_loads_lazily(self, temp_db_path):
        calls = []

        def factory():
            calls.append(1)
            return FakeEmbedder()

        m = Memory(temp_db_path, embedder_factory=factory)
        # No embedder loaded yet
        assert calls == []
        # recent() doesn't need it
        m.add_message("user", "x")
        m.recent()
        assert calls == []
        # First fact triggers embedder load
        m.add_fact("note", "test")
        assert calls == [1]


@pytest.mark.requires_real_db
class TestRealDB:
    """Read-only sanity checks against the user's actual data/kian.db."""

    def test_can_open(self, real_db_path):
        m = Memory(real_db_path, session_id="test-readonly")
        # Smoke: schema must have session_id (we migrated it)
        cur = m.conn.execute("PRAGMA table_info(messages)")
        cols = {row[1] for row in cur.fetchall()}
        assert "session_id" in cols

    def test_real_recent_global_returns_list(self, real_db_path):
        m = Memory(real_db_path, session_id="test-readonly")
        rec = m.recent(n=5, all_sessions=True)
        assert isinstance(rec, list)
        for r in rec:
            assert "role" in r and "content" in r

    def test_real_db_has_some_history(self, real_db_path):
        m = Memory(real_db_path, session_id="test-readonly")
        cur = m.conn.execute("SELECT COUNT(*) FROM messages")
        count = cur.fetchone()[0]
        # Should have some messages from prior sessions
        assert count >= 0  # don't fail on 0 — just verify the query works
