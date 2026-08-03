"""Hybrid retrieval: Reciprocal Rank Fusion (RRF) over minsearch + Qdrant.

minsearch never exposes a raw similarity score (see SearchResult.score's
docstring in records.py) - only ranked order. RRF only needs rank position,
not comparable score magnitudes across backends, so it's the natural fusion
method here; a weighted-score blend isn't possible without one.
"""

from __future__ import annotations

from typing import Any

from retrieval.base import RetrievalIndex
from retrieval.records import IndexedChunk, SearchResult

RRF_K = 60


class HybridIndex:
    def __init__(self, minsearch_index: RetrievalIndex, qdrant_index: RetrievalIndex):
        self._minsearch = minsearch_index
        self._qdrant = qdrant_index

    def search(self, query: str, limit: int = 5, filters: dict[str, Any] | None = None) -> list[SearchResult]:
        # Pull a larger pool from each backend than `limit` so fusion has
        # enough candidates to re-rank, not just each backend's own top-N.
        pool = max(limit * 4, 20)

        scores: dict[str, float] = {}
        records: dict[str, IndexedChunk] = {}
        for backend_results in (
            self._minsearch.search(query, limit=pool, filters=filters),
            self._qdrant.search(query, limit=pool, filters=filters),
        ):
            for rank, result in enumerate(backend_results, start=1):
                doc_id = result.record.id
                scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (RRF_K + rank)
                records[doc_id] = result.record

        ranked_ids = sorted(scores, key=lambda doc_id: scores[doc_id], reverse=True)[:limit]
        return [SearchResult(record=records[doc_id], score=scores[doc_id]) for doc_id in ranked_ids]
