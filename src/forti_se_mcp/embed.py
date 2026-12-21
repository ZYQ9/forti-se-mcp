"""One embedding model for build and query time (local ONNX, no API key)."""

from __future__ import annotations

import os
import struct
from functools import lru_cache
from pathlib import Path

from platformdirs import user_cache_dir

MODEL = "BAAI/bge-small-en-v1.5"
DIM = 384
# bge models expect this prefix on queries (not on passages).
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


def cache_dir() -> Path:
    return Path(os.environ.get("FORTI_SE_MODEL_CACHE") or user_cache_dir("forti-se-mcp", False)) / "models"


@lru_cache(maxsize=1)
def _model():
    from fastembed import TextEmbedding

    return TextEmbedding(MODEL, cache_dir=str(cache_dir()))


def pack(vec) -> bytes:
    return struct.pack(f"{DIM}f", *vec)


def embed_passages(texts: list[str], batch_size: int = 64):
    for v in _model().embed(texts, batch_size=batch_size):
        yield pack(v)


def embed_query(text: str) -> bytes:
    v = next(iter(_model().embed([QUERY_PREFIX + text])))
    return pack(v)
