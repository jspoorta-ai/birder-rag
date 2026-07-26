"""Offline tests for ingestion.traits — small in-memory DataFrames, no xlsx needed."""

from __future__ import annotations

import pandas as pd
import pytest

from ingestion.models import MigratoryStatus
from ingestion.traits import (
    empty_avonet_df,
    empty_birdbase_df,
    load_avonet,
    load_birdbase,
    merge_species_traits,
    normalize_scientific_name,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Turdus philomelos", "turdus philomelos"),
        ("  Turdus   philomelos  ", "turdus philomelos"),
        ("Turdus philomelos clarkei", "turdus philomelos"),  # trinomial -> binomial
        ("TURDUS PHILOMELOS", "turdus philomelos"),
        (None, None),
        (float("nan"), None),
        ("", None),
    ],
)
def test_normalize_scientific_name(raw, expected):
    assert normalize_scientific_name(raw) == expected


def _species_list():
    return [
        {
            "title": "Song Thrush",
            "common_name": "Song Thrush",
            "scientific_name": "Turdus philomelos",
            "url": "https://en.wikipedia.org/wiki/Song_Thrush",
            "accidental": False,
        },
        {
            "title": "Egyptian Goose",
            "common_name": "Egyptian Goose",
            "scientific_name": "Alopochen aegyptiaca",
            "url": "https://en.wikipedia.org/wiki/Egyptian_Goose",
            "accidental": False,
        },
        {
            "title": "Unmatched Bird",
            "common_name": "Unmatched Bird",
            "scientific_name": "Nomatchus fictus",
            "url": "https://en.wikipedia.org/wiki/Unmatched_Bird",
            "accidental": False,
        },
    ]


def _ioc_df():
    return pd.DataFrame(
        [
            {
                "scientific_name": "Turdus philomelos",
                "common_name_en": "Song Thrush",
                "common_name_nl": "Zanglijster",
                "_join_key": "turdus philomelos",
            },
            {
                "scientific_name": "Alopochen aegyptiaca",
                "common_name_en": "Egyptian Goose",
                "common_name_nl": "Nijlgans",
                "_join_key": "alopochen aegyptiaca",
            },
        ]
    )


def _birdbase_df():
    # Shape matches load_birdbase()'s output columns, built directly rather
    # than through load_birdbase() itself so this fixture doesn't depend on
    # real BIRDBASE header names.
    return pd.DataFrame(
        [
            {
                "scientific_name": "Turdus philomelos",
                "body_mass_g": 70.0,
                "primary_habitat": "Forest",
                "primary_diet": "Invertebrate",
                "clutch_min": 3,
                "clutch_max": 5,
                "nest_type": "CP",
                "migratory_status": MigratoryStatus.MIGRATORY.value,
                "_join_key": "turdus philomelos",
            }
        ]
    )


def _avonet_df():
    return pd.DataFrame(
        [
            {
                "scientific_name": "Turdus philomelos",
                "beak_length_mm": 12.1,
                "beak_width_mm": 5.0,
                "beak_depth_mm": 5.5,
                "wing_length_mm": 118.0,
                "tail_length_mm": 80.0,
                "tarsus_length_mm": 29.0,
                "_join_key": "turdus philomelos",
            }
        ]
    )


def test_merge_populates_fields_for_fully_matched_species():
    results, report = merge_species_traits(_species_list(), _ioc_df(), _birdbase_df(), _avonet_df())

    thrush = next(r for r in results if r.scientific_name == "Turdus philomelos")
    assert thrush.common_name_nl == "Zanglijster"
    assert thrush.body_mass_g == 70.0
    assert thrush.primary_habitat == "Forest"
    assert thrush.clutch_min == 3
    assert thrush.clutch_max == 5
    assert thrush.migratory_status == MigratoryStatus.MIGRATORY
    assert thrush.beak_length_mm == 12.1
    assert thrush.source_flags.ioc_matched is True
    assert thrush.source_flags.birdbase_matched is True
    assert thrush.source_flags.avonet_matched is True
    assert "Song Thrush" in thrush.summary
    assert "Turdus philomelos" in thrush.summary


def test_merge_is_non_fatal_on_partial_matches():
    results, report = merge_species_traits(_species_list(), _ioc_df(), _birdbase_df(), _avonet_df())

    goose = next(r for r in results if r.scientific_name == "Alopochen aegyptiaca")
    assert goose.source_flags.ioc_matched is True
    assert goose.source_flags.birdbase_matched is False
    assert goose.source_flags.avonet_matched is False
    assert goose.body_mass_g is None
    assert goose.beak_length_mm is None
    # IOC name still resolved even though BIRDBASE/AVONET missed.
    assert goose.common_name_nl == "Nijlgans"


def test_merge_reports_and_falls_back_to_wikipedia_name_when_fully_unmatched():
    results, report = merge_species_traits(_species_list(), _ioc_df(), _birdbase_df(), _avonet_df())

    unmatched = next(r for r in results if r.scientific_name == "Nomatchus fictus")
    assert unmatched.source_flags.ioc_matched is False
    assert unmatched.common_name_nl is None
    assert unmatched.common_name_en == "Unmatched Bird"  # falls back to Wikipedia's own name
    assert unmatched.migratory_status == MigratoryStatus.UNKNOWN

    assert report["total_species"] == 3
    assert "Unmatched Bird" in report["ioc_unmatched"]
    assert "Unmatched Bird" in report["birdbase_unmatched"]
    assert "Unmatched Bird" in report["avonet_unmatched"]
    assert "Song Thrush" not in report["ioc_unmatched"]


def test_merge_works_with_empty_birdbase_and_avonet_frames():
    results, report = merge_species_traits(_species_list(), _ioc_df(), empty_birdbase_df(), empty_avonet_df())

    assert len(results) == 3
    for r in results:
        assert r.source_flags.birdbase_matched is False
        assert r.source_flags.avonet_matched is False
        assert r.body_mass_g is None
        assert r.beak_length_mm is None


def test_load_birdbase_collapses_migration_flags_by_priority():
    raw = pd.DataFrame(
        [
            {
                "Latin (BirdLife > IOC > Clements>AviList)": "Turdus philomelos",
                "Average Mass": 70.0,
                "Primary Habitat": "Forest",
                "Primary Diet": "Invertebrate",
                "Clutch_Min": 3,
                "Clutch_Max": 5,
                "Nest_Type": "CP",
                "Mig": 1,
                "Alt": None,
                "Irreg": None,
                "Disp": None,
                "Sed": None,
            },
            {
                "Latin (BirdLife > IOC > Clements>AviList)": "Alopochen aegyptiaca",
                "Average Mass": 2000.0,
                "Primary Habitat": "Wetland",
                "Primary Diet": "Herbivore",
                "Clutch_Min": 6,
                "Clutch_Max": 12,
                "Nest_Type": "CV",
                "Mig": None,
                "Alt": None,
                "Irreg": None,
                "Disp": None,
                "Sed": 1,
            },
        ]
    )

    out = load_birdbase(raw)

    thrush = out[out["scientific_name"] == "Turdus philomelos"].iloc[0]
    goose = out[out["scientific_name"] == "Alopochen aegyptiaca"].iloc[0]
    assert thrush["migratory_status"] == MigratoryStatus.MIGRATORY.value
    assert goose["migratory_status"] == MigratoryStatus.SEDENTARY.value


def test_load_avonet_selects_morphology_only():
    raw = pd.DataFrame(
        [
            {
                "Species1": "Turdus philomelos",
                "Beak.Length_Culmen": 12.1,
                "Beak.Width": 5.0,
                "Beak.Depth": 5.5,
                "Wing.Length": 118.0,
                "Tail.Length": 80.0,
                "Tarsus.Length": 29.0,
                "Mass": 70.0,
                "Habitat": "Forest",
                "Migration": 2,
            }
        ]
    )

    out = load_avonet(raw)

    assert "beak_length_mm" in out.columns
    assert "mass" not in [c.lower() for c in out.columns]
    assert "habitat" not in [c.lower() for c in out.columns]
