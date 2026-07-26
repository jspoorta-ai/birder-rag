"""Tests for MinsearchIndex — real minsearch, no network/Docker needed (in-memory TF-IDF)."""

from __future__ import annotations

from retrieval.minsearch_index import MinsearchIndex
from retrieval.records import IndexedChunk


def _records():
    return [
        IndexedChunk(
            id="thrush--desc--0",
            species="Song Thrush",
            scientific_name="Turdus philomelos",
            section="Description",
            text="A small brown bird with a speckled breast, often seen singing from a perch.",
            url="https://en.wikipedia.org/wiki/Song_Thrush",
            primary_habitat="Woodland",
            body_mass_g=70.0,
            migratory_status="migratory",
        ),
        IndexedChunk(
            id="goose--desc--0",
            species="Egyptian Goose",
            scientific_name="Alopochen aegyptiaca",
            section="Description",
            text="A large water bird with a distinctive dark eye patch, found near lakes and canals.",
            url="https://en.wikipedia.org/wiki/Egyptian_Goose",
            primary_habitat="Wetland",
            body_mass_g=2000.0,
            migratory_status="sedentary",
        ),
    ]


def test_search_returns_the_relevant_record_first():
    index = MinsearchIndex(_records())

    results = index.search("speckled breast singing", limit=2)

    assert results[0].record.species == "Song Thrush"
    assert results[0].score is None  # minsearch doesn't expose raw scores


def test_keyword_filter_restricts_results():
    index = MinsearchIndex(_records())

    results = index.search("bird", filters={"primary_habitat": "Wetland"}, limit=5)

    assert all(r.record.primary_habitat == "Wetland" for r in results)
    assert any(r.record.species == "Egyptian Goose" for r in results)
    assert not any(r.record.species == "Song Thrush" for r in results)


def test_numeric_range_filter_restricts_results():
    index = MinsearchIndex(_records())

    results = index.search("bird", filters={"body_mass_g": [(">=", 1000)]}, limit=5)

    assert all((r.record.body_mass_g or 0) >= 1000 for r in results)
    assert any(r.record.species == "Egyptian Goose" for r in results)
    assert not any(r.record.species == "Song Thrush" for r in results)


def test_no_matches_returns_empty_list():
    index = MinsearchIndex(_records())

    results = index.search("bird", filters={"primary_habitat": "Desert"}, limit=5)

    assert results == []
