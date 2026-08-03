"""Tests for HybridIndex's RRF fusion — fake backends, no minsearch/Qdrant needed."""

from __future__ import annotations

from retrieval.hybrid import HybridIndex
from retrieval.records import IndexedChunk, SearchResult


def _record(doc_id: str) -> IndexedChunk:
    return IndexedChunk(
        id=doc_id,
        species=doc_id,
        scientific_name=f"Testus {doc_id}",
        section="Description",
        text=f"text for {doc_id}",
        url=f"https://example.com/{doc_id}",
    )


class FakeIndex:
    """Returns a fixed ranking regardless of query, for deterministic RRF tests."""

    def __init__(self, ranked_ids: list[str]):
        self._records = {doc_id: _record(doc_id) for doc_id in ranked_ids}
        self._ranked_ids = ranked_ids

    def search(self, query: str, limit: int = 5, filters=None) -> list[SearchResult]:
        return [SearchResult(record=self._records[doc_id], score=None) for doc_id in self._ranked_ids[:limit]]


def test_doc_ranked_highly_by_both_backends_wins():
    minsearch = FakeIndex(["a", "b", "c"])
    qdrant = FakeIndex(["b", "a", "d"])
    hybrid = HybridIndex(minsearch, qdrant)

    results = hybrid.search("query", limit=4)

    top_two = {results[0].record.id, results[1].record.id}
    assert top_two == {"a", "b"}


def test_doc_present_in_only_one_backend_still_appears():
    minsearch = FakeIndex(["a"])
    qdrant = FakeIndex(["d"])
    hybrid = HybridIndex(minsearch, qdrant)

    results = hybrid.search("query", limit=5)

    assert {r.record.id for r in results} == {"a", "d"}


def test_limit_truncates_fused_results():
    minsearch = FakeIndex(["a", "b", "c", "d", "e"])
    qdrant = FakeIndex(["e", "d", "c", "b", "a"])
    hybrid = HybridIndex(minsearch, qdrant)

    results = hybrid.search("query", limit=2)

    assert len(results) == 2
