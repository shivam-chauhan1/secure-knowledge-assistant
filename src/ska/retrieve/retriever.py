"""Retriever: filter to the Team's Visible_Set first, then score and rank.

The Team's immutable row mask is applied before any similarity or reranking, so
Restricted_Documents are never scored. Cosine similarity and the cross-encoder
score each Chunk independently; there is no corpus-wide statistic (no IDF, no
global normalisation) anywhere in the path. Visibility depends on the Team_Tag
and Access_Policy only (via ``Index.mask_for``), never on confidentiality.
"""
from __future__ import annotations

import numpy as np

from ska.config import DEFAULT_RELEVANCE_THRESHOLD
from ska.model import RetrievedChunk
from ska.protocols import EmbedderProtocol, RerankerProtocol
from ska.retrieve.index import Index

DEFAULT_CANDIDATE_POOL_SIZE = 20
DEFAULT_TOP_K = 5


class Retriever:
    """Read-only after construction; holds no per-request state."""

    def __init__(
        self,
        index: Index,
        embedder: EmbedderProtocol,
        reranker: RerankerProtocol,
        *,
        candidate_pool_size: int = DEFAULT_CANDIDATE_POOL_SIZE,
        relevance_threshold: float = DEFAULT_RELEVANCE_THRESHOLD,
    ) -> None:
        if candidate_pool_size < 1:
            raise ValueError("candidate_pool_size must be at least 1")
        self._index = index
        self._embedder = embedder
        self._reranker = reranker
        self._pool = candidate_pool_size
        self._threshold = relevance_threshold

    def search(self, query: str, team: str, top_k: int = DEFAULT_TOP_K) -> list[RetrievedChunk]:
        if top_k < 1:
            return []
        index = self._index
        mask = index.mask_for(team)  # unknown Team -> all False (fail closed)
        rows = np.flatnonzero(mask)
        if rows.size == 0:
            return []

        qvec = np.asarray(self._embedder.encode([query]), dtype=np.float32)[0]
        # Similarity over masked rows only.
        sims = index.matrix[rows] @ qvec

        # Deterministic candidate selection: similarity descending, chunk_id ascending.
        chunks = index.chunks
        order = sorted(
            range(rows.size),
            key=lambda i: (-float(sims[i]), chunks[int(rows[i])].meta.chunk_id),
        )[: self._pool]
        candidates = [chunks[int(rows[i])] for i in order]

        scores = self._reranker.score(query, [c.text for c in candidates])
        scored = [
            RetrievedChunk(meta=c.meta, rerank_score=float(s), text=c.text)
            for c, s in zip(candidates, scores)
            if float(s) >= self._threshold
        ]
        scored.sort(key=lambda r: (-r.rerank_score, r.meta.chunk_id))
        return scored[:top_k]


__all__ = ["Retriever", "DEFAULT_CANDIDATE_POOL_SIZE", "DEFAULT_TOP_K"]
