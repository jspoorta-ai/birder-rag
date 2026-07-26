"""Keyword-search backend, wrapping minsearch.Index."""

from __future__ import annotations

from typing import Any

from minsearch import Index

from retrieval.records import KEYWORD_FIELDS, NUMERIC_FIELDS, TEXT_FIELDS, IndexedChunk, SearchResult


class MinsearchIndex:
    def __init__(self, records: list[IndexedChunk]):
        self._records_by_index = list(records)
        self._index = Index(text_fields=TEXT_FIELDS, keyword_fields=KEYWORD_FIELDS, numeric_fields=NUMERIC_FIELDS)
        # model_dump(mode="json") so enums/etc. become plain JSON-safe values -
        # minsearch does keyword equality checks on raw field values.
        self._index.fit([r.model_dump(mode="json") for r in self._records_by_index])

    def search(self, query: str, limit: int = 5, filters: dict[str, Any] | None = None) -> list[SearchResult]:
        docs = self._index.search(query, filter_dict=filters, num_results=limit, output_ids=True)
        results = []
        for doc in docs:
            record = self._records_by_index[doc["_id"]]
            results.append(SearchResult(record=record, score=None))
        return results
