"""Offline tests for retrieval.records — pure Python, no index/network needed."""

from __future__ import annotations

from ingestion.models import MigratoryStatus
from retrieval.records import merge_chunks_with_traits


def _chunk(species, scientific_name, section="Description", suffix="0"):
    return {
        "id": f"{species.lower().replace(' ', '-')}--{section.lower()}--{suffix}",
        "species": species,
        "scientific_name": scientific_name,
        "section": section,
        "text": f"{species} is described here in the {section} section.",
        "url": f"https://en.wikipedia.org/wiki/{species.replace(' ', '_')}",
    }


def _traits(scientific_name, common_name_en, **overrides):
    base = {
        "scientific_name": scientific_name,
        "common_name_en": common_name_en,
        "common_name_nl": None,
        "body_mass_g": None,
        "primary_habitat": None,
        "primary_diet": None,
        "migratory_status": MigratoryStatus.UNKNOWN.value,
        "clutch_min": None,
        "clutch_max": None,
        "nest_type": None,
        "beak_length_mm": None,
        "beak_width_mm": None,
        "beak_depth_mm": None,
        "wing_length_mm": None,
        "tail_length_mm": None,
        "tarsus_length_mm": None,
        "summary": f"{common_name_en} ({scientific_name}) is a bird.",
        "source_flags": {"ioc_matched": True, "birdbase_matched": True, "avonet_matched": True},
    }
    base.update(overrides)
    return base


def test_chunks_get_matching_traits_merged_in():
    chunks = [_chunk("Song Thrush", "Turdus philomelos")]
    traits = [_traits("Turdus philomelos", "Song Thrush", body_mass_g=70.0, primary_habitat="Forest")]

    records = merge_chunks_with_traits(chunks, traits)

    chunk_records = [r for r in records if r.source == "wikipedia_chunk"]
    assert len(chunk_records) == 1
    assert chunk_records[0].body_mass_g == 70.0
    assert chunk_records[0].primary_habitat == "Forest"
    assert chunk_records[0].scientific_name == "Turdus philomelos"


def test_chunk_without_matching_traits_gets_defaults_not_a_crash():
    chunks = [_chunk("Unmatched Bird", "Nomatchus fictus")]

    records = merge_chunks_with_traits(chunks, species_traits=[])

    chunk_records = [r for r in records if r.source == "wikipedia_chunk"]
    assert len(chunk_records) == 1
    assert chunk_records[0].body_mass_g is None
    assert chunk_records[0].migratory_status == "unknown"


def test_species_with_a_summary_gets_a_synthesized_summary_record():
    chunks = [_chunk("Song Thrush", "Turdus philomelos")]
    traits = [_traits("Turdus philomelos", "Song Thrush")]

    records = merge_chunks_with_traits(chunks, traits)

    summary_records = [r for r in records if r.source == "species_summary"]
    assert len(summary_records) == 1
    assert summary_records[0].section == "Traits Summary"
    assert summary_records[0].text == "Song Thrush (Turdus philomelos) is a bird."
    assert summary_records[0].url == "https://en.wikipedia.org/wiki/Song_Thrush"  # borrowed from a matching chunk


def test_species_without_a_summary_gets_no_summary_record():
    chunks = [_chunk("Song Thrush", "Turdus philomelos")]
    traits = [_traits("Turdus philomelos", "Song Thrush", summary="")]

    records = merge_chunks_with_traits(chunks, traits)

    assert not [r for r in records if r.source == "species_summary"]


def test_total_record_count_is_chunks_plus_summaries():
    chunks = [
        _chunk("Song Thrush", "Turdus philomelos", section="Description"),
        _chunk("Song Thrush", "Turdus philomelos", section="Diet", suffix="1"),
        _chunk("Egyptian Goose", "Alopochen aegyptiaca"),
    ]
    traits = [
        _traits("Turdus philomelos", "Song Thrush"),
        _traits("Alopochen aegyptiaca", "Egyptian Goose"),
    ]

    records = merge_chunks_with_traits(chunks, traits)

    assert len(records) == 3 + 2  # 3 chunks + 2 per-species summaries
