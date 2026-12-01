"""Structural interfaces for the embedding and reranking models."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, Sequence, runtime_checkable

if TYPE_CHECKING:
    import numpy as np


@runtime_checkable
class EmbedderProtocol(Protocol):
    @property
    def max_input_length(self) -> int: ...

    @property
    def model_id(self) -> str: ...

    @property
    def revision(self) -> str: ...

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        """Return an L2-normalised float32 matrix of shape (len(texts), D)."""
        ...


@runtime_checkable
class RerankerProtocol(Protocol):
    def score(self, query: str, texts: Sequence[str]) -> list[float]:
        """Score each (query, text) pair independently."""
        ...
