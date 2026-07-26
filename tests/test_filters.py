"""Offline tests for retrieval.filters — pure translation logic, no Qdrant server needed."""

from __future__ import annotations

import pytest
from qdrant_client.http import models

from retrieval.filters import to_qdrant_filter


def test_none_filters_returns_none():
    assert to_qdrant_filter(None) is None
    assert to_qdrant_filter({}) is None


def test_exact_match_becomes_match_value():
    result = to_qdrant_filter({"primary_habitat": "Wetland"})

    assert len(result.must) == 1
    condition = result.must[0]
    assert condition.key == "primary_habitat"
    assert condition.match == models.MatchValue(value="Wetland")


def test_list_becomes_match_any():
    result = to_qdrant_filter({"primary_habitat": ["Wetland", "Forest"]})

    condition = result.must[0]
    assert condition.match == models.MatchAny(any=["Wetland", "Forest"])


def test_range_tuples_become_range_condition():
    result = to_qdrant_filter({"body_mass_g": [(">=", 100), ("<", 500)]})

    condition = result.must[0]
    assert condition.range == models.Range(gte=100, lt=500)


def test_multiple_fields_combined_with_and():
    result = to_qdrant_filter({"primary_habitat": "Wetland", "migratory_status": "migratory"})

    assert len(result.must) == 2
    keys = {c.key for c in result.must}
    assert keys == {"primary_habitat", "migratory_status"}


def test_unsupported_range_operator_raises():
    with pytest.raises(ValueError):
        to_qdrant_filter({"body_mass_g": [("==", 100)]})
