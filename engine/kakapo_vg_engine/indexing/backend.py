"""Swappable VectorIndexBackend protocol and USearch cosine HNSW implementation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import numpy as np
from numpy.typing import NDArray


@dataclass(frozen=True)
class VectorSearchHit:
    vector_key: int
    cosine_similarity: float


@runtime_checkable
class VectorIndexBackend(Protocol):
    """Abstract local vector index protocol enabling swappable backends (USearch/FAISS)."""

    @property
    def backend_name(self) -> str: ...

    @property
    def ndim(self) -> int: ...

    def size(self) -> int: ...

    def contains(self, key: int) -> bool: ...

    def all_keys(self) -> set[int]: ...

    def add_batch(self, keys: list[int], vectors: NDArray[np.float32]) -> None: ...

    def remove_keys(self, keys: list[int]) -> int: ...

    def search_batch(
        self, queries: NDArray[np.float32], top_k: int
    ) -> list[list[VectorSearchHit]]: ...

    def save(self, path: Path) -> None: ...

    def close(self) -> None: ...


class USearchBackend:
    """USearch cosine HNSW vector index backed by in-memory storage and atomic disk snapshots."""

    def __init__(self, *, ndim: int, index: Any | None = None) -> None:
        from usearch.index import Index

        if ndim <= 0:
            raise ValueError(f"Embedding dimension must be positive, got {ndim}.")
        self._ndim = int(ndim)
        self._index: Any = (
            index if index is not None else Index(ndim=self._ndim, metric="cos", dtype="f32")
        )

    @classmethod
    def load(cls, path: Path) -> USearchBackend:
        """Load a persisted .usearch index into RAM (view=False avoids Windows file locks)."""
        from usearch.index import Index

        restored = Index.restore(str(path), view=False)
        if restored is None:
            raise ValueError(f"Unable to restore USearch index from {path.name}.")
        return cls(ndim=int(restored.ndim), index=restored)

    @property
    def backend_name(self) -> str:
        return "usearch"

    @property
    def ndim(self) -> int:
        return self._ndim

    def size(self) -> int:
        if self._index is None:
            return 0
        return int(len(self._index))

    def contains(self, key: int) -> bool:
        if self._index is None or self.size() == 0:
            return False
        return bool(self._index.contains(int(key)))

    def all_keys(self) -> set[int]:
        if self._index is None or self.size() == 0:
            return set()
        return {int(k) for k in self._index.keys}

    def add_batch(self, keys: list[int], vectors: NDArray[np.float32]) -> None:
        """Upsert integer-keyed float32 vectors, replacing any duplicate keys safely."""
        if not keys or vectors.size == 0:
            return
        if vectors.ndim != 2 or vectors.shape[0] != len(keys) or vectors.shape[1] != self._ndim:
            raise ValueError(
                f"Expected vectors shape ({len(keys)}, {self._ndim}), got {vectors.shape}."
            )

        existing = [int(k) for k in keys if self.contains(int(k))]
        if existing:
            self.remove_keys(existing)

        key_arr = np.asarray(keys, dtype=np.uint64)
        vec_arr = np.ascontiguousarray(vectors, dtype=np.float32)
        self._index.add(key_arr, vec_arr)

    def remove_keys(self, keys: list[int]) -> int:
        if self._index is None or not keys or self.size() == 0:
            return 0
        present = [int(k) for k in keys if self.contains(int(k))]
        if not present:
            return 0
        for key in present:
            self._index.remove(key)
        return len(present)

    def search_batch(
        self, queries: NDArray[np.float32], top_k: int
    ) -> list[list[VectorSearchHit]]:
        """Query top-K nearest neighbors for each row in queries, converting distance to cosine."""
        if queries.ndim == 1:
            queries = queries[None, :]
        n_queries = int(queries.shape[0])
        if self._index is None or self.size() == 0 or n_queries == 0 or top_k <= 0:
            return [[] for _ in range(n_queries)]
        if queries.shape[1] != self._ndim:
            raise ValueError(
                f"Query vector dim {queries.shape[1]} does not match index dim {self._ndim}."
            )

        k = min(int(top_k), self.size())
        q_arr = np.ascontiguousarray(queries, dtype=np.float32)
        raw_matches = self._index.search(q_arr, count=k)

        results: list[list[VectorSearchHit]] = []
        if n_queries == 1 and getattr(raw_matches.keys, "ndim", 1) == 1:
            row_hits = [
                VectorSearchHit(
                    vector_key=int(key),
                    cosine_similarity=round(max(-1.0, min(1.0, 1.0 - float(dist))), 6),
                )
                for key, dist in zip(raw_matches.keys, raw_matches.distances, strict=False)
            ]
            results.append(row_hits)
            return results

        for row in raw_matches:
            row_hits = [
                VectorSearchHit(
                    vector_key=int(key),
                    cosine_similarity=round(max(-1.0, min(1.0, 1.0 - float(dist))), 6),
                )
                for key, dist in zip(row.keys, row.distances, strict=False)
            ]
            results.append(row_hits)
        return results

    def save(self, path: Path) -> None:
        if self._index is None:
            raise RuntimeError("Cannot save a closed USearch index.")
        path.parent.mkdir(parents=True, exist_ok=True)
        self._index.save(str(path))

    def close(self) -> None:
        self._index = None
