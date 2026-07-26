"""Offline tests for ingestion.wikipedia — all HTTP is stubbed, no network."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from ingestion.models import Chunk
from ingestion.wikipedia import (
    KEEP_SECTIONS,
    build_chunks,
    chunk_text,
    fetch_article_text,
    fetch_species_list,
    split_into_sections,
)

LIST_PAGE_HTML = """
<ul>
<li><a href="/wiki/Song_Thrush" title="Song Thrush">Song Thrush</a>, <i>Turdus philomelos</i></li>
<li><a href="/wiki/Some_Vagrant" title="Some Vagrant">Some Vagrant</a>, <i>Vagrans exampus</i> (A)</li>
<li><a href="/wiki/Egyptian_Goose" title="Egyptian Goose">Egyptian Goose</a>, <i>Alopochen aegyptiaca</i> (I)</li>
<li><a href="/wiki/Category:Birds" title="Category:Birds">Birds category</a>, <i>Not a species</i></li>
<li>No link here at all</li>
</ul>
"""


def _mock_session(parse_json: dict) -> MagicMock:
    session = MagicMock()
    resp = MagicMock()
    resp.json.return_value = parse_json
    resp.raise_for_status.return_value = None
    session.get.return_value = resp
    return session


def test_fetch_species_list_excludes_accidentals_by_default():
    session = _mock_session({"parse": {"text": LIST_PAGE_HTML}})

    species = fetch_species_list(session, include_accidentals=False)

    titles = {s["title"] for s in species}
    assert "Song Thrush" in titles
    assert "Egyptian Goose" in titles
    assert "Some Vagrant" not in titles  # accidental, excluded by default
    assert "Category:Birds" not in titles  # not a real species link


def test_fetch_species_list_includes_accidentals_when_requested():
    session = _mock_session({"parse": {"text": LIST_PAGE_HTML}})

    species = fetch_species_list(session, include_accidentals=True)

    titles = {s["title"] for s in species}
    assert "Some Vagrant" in titles
    vagrant = next(s for s in species if s["title"] == "Some Vagrant")
    assert vagrant["accidental"] is True


def test_fetch_species_list_captures_scientific_name_and_url():
    session = _mock_session({"parse": {"text": LIST_PAGE_HTML}})

    species = fetch_species_list(session, include_accidentals=False)

    thrush = next(s for s in species if s["title"] == "Song Thrush")
    assert thrush["scientific_name"] == "Turdus philomelos"
    assert thrush["url"] == "https://en.wikipedia.org/wiki/Song_Thrush"


def test_fetch_species_list_raises_on_api_error():
    session = _mock_session({"error": {"code": "missingtitle"}})

    with pytest.raises(RuntimeError):
        fetch_species_list(session, include_accidentals=False)


def test_fetch_article_text_returns_extract():
    session = _mock_session({"query": {"pages": [{"extract": "Some article text."}]}})

    text = fetch_article_text(session, "Song Thrush")

    assert text == "Some article text."


def test_fetch_article_text_returns_none_when_missing():
    session = _mock_session({"query": {"pages": [{"missing": True}]}})

    assert fetch_article_text(session, "Nonexistent Bird") is None


def test_split_into_sections_puts_lead_paragraph_under_summary():
    extract = "Lead paragraph text.\n\n== Description ==\nDescription text.\n\n== References ==\nRef text."

    sections = split_into_sections(extract)

    names = [name for name, _ in sections]
    assert names[0] == "Summary"
    assert "Description" in names
    assert "References" in names


def test_chunk_text_splits_long_text_on_paragraph_boundaries():
    long_text = "\n".join(f"Paragraph {i} " + "word " * 40 for i in range(20))

    chunks = chunk_text(long_text)

    assert len(chunks) > 1
    for chunk in chunks:
        assert len(chunk) <= 1200 + 200  # target + slack for the carried overlap


def test_chunk_text_returns_single_chunk_for_short_text():
    short_text = "A short section."

    assert chunk_text(short_text) == [short_text]


def test_build_chunks_filters_to_keep_sections_and_prefixes_text():
    species = {
        "title": "Song Thrush",
        "common_name": "Song Thrush",
        "scientific_name": "Turdus philomelos",
        "url": "https://en.wikipedia.org/wiki/Song_Thrush",
    }
    extract = (
        "Lead paragraph about the bird, long enough to pass the minimum chunk "
        "length threshold that this module enforces before keeping a chunk. " * 3
        + "\n\n== References ==\nSome citation text that should be dropped entirely."
    )

    chunks = build_chunks(species, extract)

    assert len(chunks) >= 1
    assert all(isinstance(c, Chunk) for c in chunks)
    assert all(c.section.lower() in KEEP_SECTIONS for c in chunks)
    assert all(c.text.startswith("Song Thrush (Turdus philomelos) —") for c in chunks)
    assert not any("References" in c.section for c in chunks)


def test_chunk_is_json_serializable():
    species = {
        "title": "Song Thrush",
        "common_name": "Song Thrush",
        "scientific_name": "Turdus philomelos",
        "url": "https://en.wikipedia.org/wiki/Song_Thrush",
    }
    extract = "Short summary text that is at least two hundred characters long. " * 3

    chunks = build_chunks(species, extract)

    json.dumps([c.model_dump() for c in chunks])  # should not raise
