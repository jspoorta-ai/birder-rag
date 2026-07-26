"""Translates the shared minsearch-shaped filter_dict into a Qdrant Filter.

See retrieval.base for the shared filter_dict shape this mirrors.
"""

from __future__ import annotations

from typing import Any

from qdrant_client.http import models

_OP_TO_RANGE_KWARG = {">=": "gte", ">": "gt", "<=": "lte", "<": "lt"}


def to_qdrant_filter(filters: dict[str, Any] | None) -> models.Filter | None:
    if not filters:
        return None

    conditions: list[models.FieldCondition] = []
    for field, value in filters.items():
        if isinstance(value, list) and value and isinstance(value[0], tuple):
            range_kwargs = {}
            for op, bound in value:
                if op not in _OP_TO_RANGE_KWARG:
                    raise ValueError(f"Unsupported range operator {op!r} for field {field!r}")
                range_kwargs[_OP_TO_RANGE_KWARG[op]] = bound
            conditions.append(models.FieldCondition(key=field, range=models.Range(**range_kwargs)))
        elif isinstance(value, list):
            conditions.append(models.FieldCondition(key=field, match=models.MatchAny(any=value)))
        else:
            conditions.append(models.FieldCondition(key=field, match=models.MatchValue(value=value)))

    return models.Filter(must=conditions)
