"""
Shared record shapes for the ingestion pipeline.

These are what ingestion.wikipedia and ingestion.traits produce, what the
dlt resources in ingestion.pipeline yield, and what gets serialized into the
two committed data/*.json files — one definition instead of the schema being
implicit in three different places.
"""

from __future__ import annotations

import math

from enum import Enum

from pydantic import BaseModel, field_validator


class MigratoryStatus(str, Enum):
    SEDENTARY = "sedentary"
    MIGRATORY = "migratory"
    ALTITUDINAL = "altitudinal_migrant"
    IRRUPTIVE = "irruptive"
    DISPERSIVE = "dispersive"
    UNKNOWN = "unknown"


class Chunk(BaseModel):
    id: str
    species: str
    scientific_name: str
    section: str
    text: str
    url: str


class SourceFlags(BaseModel):
    ioc_matched: bool = False
    birdbase_matched: bool = False
    avonet_matched: bool = False


_NUMERIC_FIELDS = (
    "body_mass_g",
    "clutch_min",
    "clutch_max",
    "beak_length_mm",
    "beak_width_mm",
    "beak_depth_mm",
    "wing_length_mm",
    "tail_length_mm",
    "tarsus_length_mm",
)


class SpeciesTraits(BaseModel):
    scientific_name: str
    common_name_en: str
    common_name_nl: str | None = None

    # BIRDBASE
    body_mass_g: float | None = None
    primary_habitat: str | None = None
    primary_diet: str | None = None
    migratory_status: MigratoryStatus = MigratoryStatus.UNKNOWN
    clutch_min: int | None = None
    clutch_max: int | None = None
    nest_type: str | None = None  # raw BIRDBASE code, undecoded

    # AVONET (morphology only, per confirmed scope)
    beak_length_mm: float | None = None
    beak_width_mm: float | None = None
    beak_depth_mm: float | None = None
    wing_length_mm: float | None = None
    tail_length_mm: float | None = None
    tarsus_length_mm: float | None = None

    summary: str = ""
    source_flags: SourceFlags = SourceFlags()

    @field_validator(*_NUMERIC_FIELDS, mode="before")
    @classmethod
    def blank_or_nonnumeric_to_none(cls, v):
        # Source xlsx cells are sometimes NaN, empty string, or a stray
        # non-numeric marker (BIRDBASE uses "T" for "trace" in some diet
        # columns) — coerce anything unparseable to None rather than
        # raising, consistent with this pipeline's non-fatal join-mismatch
        # handling elsewhere.
        if v is None:
            return None
        if isinstance(v, float) and math.isnan(v):
            return None
        if isinstance(v, str):
            v = v.strip()
            if not v or not v.replace(".", "", 1).lstrip("-").isdigit():
                return None
        return v
