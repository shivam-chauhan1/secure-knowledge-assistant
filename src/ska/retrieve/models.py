"""Offline embedder and reranker wrappers (Requirements 5.4, 6.2, 6.3, 6.6, 21.9).

Models are loaded from the local Hugging Face cache at pinned revisions. A model
missing from the cache stops start-up with a ConfigurationError; no network
call is made (the snapshot is resolved with ``local_files_only=True`` and the
model is then loaded from that local directory).
"""

from __future__ import annotations

import os
import threading
from typing import Sequence

import numpy as np

from ska.errors import ConfigurationError

_thread_lock = threading.Lock()
_threads_configured = False


def configure_runtime(threads: int = 0) -> None:
    """Fix the torch thread count once and turn tokenizer parallelism off."""
    global _threads_configured
    os.environ["TOKENIZERS_PARALLELISM"] = "false"
    with _thread_lock:
        if _threads_configured:
            return
        import torch

        torch.set_num_threads(threads if threads > 0 else (os.cpu_count() or 1))
        _threads_configured = True


def resolve_cached_model(model_id: str, revision: str) -> str:
    """Return the local snapshot directory for a pinned model, offline only."""
    from huggingface_hub import snapshot_download

    try:
        return snapshot_download(
            repo_id=model_id, revision=revision, local_files_only=True
        )
    except Exception as exc:  # missing repo, revision or files in the cache
        raise ConfigurationError(
            f"model {model_id!r} at revision {revision!r} is not in the offline "
            "cache; populate it at build time (no network access is attempted)"
        ) from exc


class Embedder:
    """sentence-transformers embedder returning L2-normalised float32 vectors."""

    def __init__(self, model_id: str, revision: str, threads: int = 0) -> None:
        configure_runtime(threads)
        path = resolve_cached_model(model_id, revision)
        from sentence_transformers import SentenceTransformer

        self._model_id = model_id
        self._revision = revision
        self._model = SentenceTransformer(path, device="cpu")
        self._model.eval()

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def revision(self) -> str:
        return self._revision

    @property
    def max_input_length(self) -> int:
        return int(self._model.max_seq_length)

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        if len(texts) == 0:
            dim = self._model.get_sentence_embedding_dimension() or 0
            return np.zeros((0, dim), dtype=np.float32)
        vectors = self._model.encode(
            list(texts),
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return np.asarray(vectors, dtype=np.float32)


class Reranker:
    """CrossEncoder reranker; scores each (query, text) pair independently."""

    def __init__(
        self, model_id: str, revision: str, max_length: int = 512, threads: int = 0
    ) -> None:
        configure_runtime(threads)
        path = resolve_cached_model(model_id, revision)
        from sentence_transformers import CrossEncoder

        self._model_id = model_id
        self._revision = revision
        self._max_length = max_length
        self._model = CrossEncoder(path, max_length=max_length, device="cpu")

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def revision(self) -> str:
        return self._revision

    @property
    def max_input_length(self) -> int:
        return self._max_length

    def score(self, query: str, texts: Sequence[str]) -> list[float]:
        if len(texts) == 0:
            return []
        scores = self._model.predict(
            [(query, t) for t in texts],
            batch_size=16,
            show_progress_bar=False,
            convert_to_numpy=True,
        )
        return [float(s) for s in np.asarray(scores).reshape(-1)]
