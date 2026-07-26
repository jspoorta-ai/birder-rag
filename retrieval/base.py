"""
Shared retrieval interface both backends implement, so Day 2's evaluation
script can swap keyword/vector/hybrid retrieval without touching the eval
logic itself.

`filters` uses minsearch's own filter_dict shape (see minsearch.Index.search's
docstring) as the one shared format - MinsearchIndex passes it straight
through, QdrantIndex translates it (see filters.py). Supported shapes:
    {"field": "value"}                        exact match
    {"field": ["v1", "v2"]}                    match any
    {"field": [(">=", value), ("<", value)]}   numeric/date range
    multiple fields are combined with AND
"""

from __future__ import annotations

from typing import Any, Protocol

from retrieval.records import SearchResult


class RetrievalIndex(Protocol):
    def search(self, query: str, limit: int = 5, filters: dict[str, Any] | None = None) -> list[SearchResult]: ...
