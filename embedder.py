"""
kian/orchestrator/embedder.py
------------------------------
Module-level singleton for sentence-transformers.
Import get_embedder() wherever you need embeddings.
Never call SentenceTransformer() directly anywhere else.
"""
from __future__ import annotations
import logging
from typing import Optional

log = logging.getLogger("kian.orchestrator.embedder")

_MODEL_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
_instance: Optional[object] = None          # SentenceTransformer once loaded


def get_embedder():
    """
    Return the shared SentenceTransformer, loading once on first call.
    Returns None if loading fails (callers must handle None gracefully).
    """
    global _instance
    if _instance is not None:
        return _instance

    log.info("Loading embedder %s on CPU …", _MODEL_NAME)
    try:
        from sentence_transformers import SentenceTransformer
        _instance = SentenceTransformer(_MODEL_NAME, device="cpu")
        log.info("Embedder ready.")
    except Exception as exc:
        log.error("Embedder failed to load: %s", exc)
        return None

    return _instance
