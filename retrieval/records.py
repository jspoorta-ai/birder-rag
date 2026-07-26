"""
The document shape actually indexed into minsearch/Qdrant: a Wikipedia chunk
(or a synthesized per-species summary) with that species' BIRDBASE/AVONET
traits merged in as flat fields.

Per the standing architecture decision (see CLAUDE.md), traits are carried as
filterable fields on each record, not flattened into the searchable text
alongside prose chunks - `text` stays the prose (or the templated summary
line); everything else is metadata for exact-match/range filtering.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel

from ingestion.models import MigratoryStatus

# Numeric/keyword field groupings, shared by both backends so callers can
# build one filter dict/kwargs set that works against either index.
KEYWORD_FIELDS = ["species", "scientific_name", "section", "migratory_status", "primary_habitat", "primary_diet", "nest_type", "source"]
NUMERIC_FIELDS = [
    "body_mass_g",
    "clutch_min",
    "clutch_max",
    "beak_length_mm",
    "beak_width_mm",
    "beak_depth_mm",
    "wing_length_mm",
    "tail_length_mm",
    "tarsus_length_mm",
]
TEXT_FIELDS = ["text"]


class IndexedChunk(BaseModel):
    id: str
    species: str
    scientific_name: str
    section: str
    text: str
    url: str
    source: Literal["wikipedia_chunk", "species_summary"] = "wikipedia_chunk"

    common_name_nl: str | None = None
    migratory_status: MigratoryStatus = MigratoryStatus.UNKNOWN
    primary_habitat: str | None = None
    primary_diet: str | None = None
    body_mass_g: float | None = None
    clutch_min: int | None = None
    clutch_max: int | None = None
    nest_type: str | None = None
    beak_length_mm: float | None = None
    beak_width_mm: float | None = None
    beak_depth_mm: float | None = None
    wing_length_mm: float | None = None
    tail_length_mm: float | None = None
    tarsus_length_mm: float | None = None


class SearchResult(BaseModel):
    record: IndexedChunk
    # minsearch doesn't expose a raw similarity score through its public API
    # (only ranked documents) - score is None for minsearch results. Callers
    # comparing backends should rely on result order/rank, not this value.
    score: float | None = None


_TRAIT_FIELDS = [f for f in IndexedChunk.model_fields if f not in {"id", "species", "scientific_name", "section", "text", "url", "source"}]


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def merge_chunks_with_traits(chunks: list[dict], species_traits: list[dict]) -> list[IndexedChunk]:
    """Join Wikipedia chunks and the per-species summary line onto BIRDBASE/AVONET
    traits by scientific name, producing the flat records both indexes consume.

    Both chunks and species_traits were derived from the same ingestion run's
    Wikipedia species list, so scientific_name strings already match exactly -
    no fuzzy normalization needed here (unlike the cross-source join in
    ingestion.traits, where the sources are genuinely independent).
    """
    traits_by_name = {t["scientific_name"]: t for t in species_traits}
    url_by_name: dict[str, str] = {}
    for chunk in chunks:
        url_by_name.setdefault(chunk["scientific_name"], chunk["url"])

    records: list[IndexedChunk] = []

    for chunk in chunks:
        traits = traits_by_name.get(chunk["scientific_name"], {})
        records.append(
            IndexedChunk(
                **chunk,
                source="wikipedia_chunk",
                **{field: traits.get(field) for field in _TRAIT_FIELDS if field != "migratory_status"},
                migratory_status=traits.get("migratory_status", MigratoryStatus.UNKNOWN),
            )
        )

    for scientific_name, traits in traits_by_name.items():
        summary = traits.get("summary")
        if not summary:
            continue
        records.append(
            IndexedChunk(
                id=f"{_slug(scientific_name)}--traits-summary",
                species=traits.get("common_name_en", scientific_name),
                scientific_name=scientific_name,
                section="Traits Summary",
                text=summary,
                url=url_by_name.get(scientific_name, ""),
                source="species_summary",
                **{field: traits.get(field) for field in _TRAIT_FIELDS if field != "migratory_status"},
                migratory_status=traits.get("migratory_status", MigratoryStatus.UNKNOWN),
            )
        )

    return records
