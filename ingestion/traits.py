"""
Trait crosswalk: Dutch/English names (IOC), BIRDBASE traits, AVONET
morphology, joined onto the Wikipedia species list by scientific name.

Deliberately dlt-free and pandas-only, so the merge logic is testable with
small in-memory DataFrames and doesn't need dlt or real xlsx files.

Column choices here are pinned to headers actually observed in the source
files during this project's planning session (2026-07-26), not assumed —
see the ingestion plan for the inspection that produced them.
"""

from __future__ import annotations

import io
import math
import os
import re

import pandas as pd
import requests

from ingestion.models import MigratoryStatus, SourceFlags, SpeciesTraits

IOC_MULTILING_URL = "https://worldbirdnames.org/Multiling%20IOC%2015.2.xlsx"


def _ioc_user_agent() -> str:
    # Read from CONTACT_EMAIL (see .env.example).
    email = os.environ.get("CONTACT_EMAIL", "no-email-provided")
    return f"birder-rag-ingest/1.0 ({email})"

BIRDBASE_SHEET = "Data"
BIRDBASE_HEADER_ROW = 1  # two-row header; row 0 is group labels

BIRDBASE_SCI_NAME_COL = "Latin (BirdLife > IOC > Clements>AviList)"
BIRDBASE_EN_NAME_COL = "English Name (BirdLife > IOC > Clements>AviList)"
BIRDBASE_COLUMNS = {
    BIRDBASE_SCI_NAME_COL: "scientific_name",
    "Average Mass": "body_mass_g",
    "Primary Habitat": "primary_habitat",
    "Primary Diet": "primary_diet",
    "Clutch_Min": "clutch_min",
    "Clutch_Max": "clutch_max",
    "Nest_Type": "nest_type",
}
# Priority order for collapsing BIRDBASE's five separate migration flag
# columns into one MigratoryStatus.
BIRDBASE_MIGRATION_FLAG_PRIORITY = [
    ("Mig", MigratoryStatus.MIGRATORY),
    ("Alt", MigratoryStatus.ALTITUDINAL),
    ("Irreg", MigratoryStatus.IRRUPTIVE),
    ("Disp", MigratoryStatus.DISPERSIVE),
    ("Sed", MigratoryStatus.SEDENTARY),
]

AVONET_SHEET = "AVONET1_BirdLife"
AVONET_COLUMNS = {
    "Species1": "scientific_name",
    "Beak.Length_Culmen": "beak_length_mm",
    "Beak.Width": "beak_width_mm",
    "Beak.Depth": "beak_depth_mm",
    "Wing.Length": "wing_length_mm",
    "Tail.Length": "tail_length_mm",
    "Tarsus.Length": "tarsus_length_mm",
}


def normalize_scientific_name(name: object) -> str | None:
    """Lowercase, collapse whitespace, and truncate to the leading binomial.

    Applied on both sides of every join so a trinomial subspecies name in one
    source (e.g. "Larus argentatus argenteus") still matches a binomial in
    another ("Larus argentatus").
    """
    if name is None or (isinstance(name, float) and name != name):  # NaN
        return None
    text = re.sub(r"\s+", " ", str(name).strip().lower())
    if not text:
        return None
    parts = text.split(" ")
    return " ".join(parts[:2])


def _read_excel_source(source: str) -> pd.ExcelFile:
    """Open an xlsx source that may be a URL or a local path.

    worldbirdnames.org rejects requests without a descriptive User-Agent
    (pandas' default urllib UA gets HTTP 465), so URLs are fetched with
    `requests` into an in-memory buffer rather than handed to pandas directly.
    """
    if source.startswith("http://") or source.startswith("https://"):
        resp = requests.get(source, headers={"User-Agent": _ioc_user_agent()}, timeout=30)
        resp.raise_for_status()
        return pd.ExcelFile(io.BytesIO(resp.content))
    return pd.ExcelFile(source)


def load_ioc_multilingual(source: str = IOC_MULTILING_URL) -> pd.DataFrame:
    """Load the IOC Multilingual World Bird List's Dutch/English name crosswalk.

    Sheet "List": one row per species (11,227 rows), columns include
    IOC_15.2 (scientific binomial), English, Dutch. The IOC master list is
    deliberately not used — it's a taxonomic outline export, not tidy
    tabular data, and adds nothing this file lacks for our purposes.
    """
    xl = _read_excel_source(source)
    df = pd.read_excel(xl, sheet_name="List")
    df = df[["IOC_15.2", "English", "Dutch"]].rename(
        columns={"IOC_15.2": "scientific_name", "English": "common_name_en", "Dutch": "common_name_nl"}
    )
    df["_join_key"] = df["scientific_name"].map(normalize_scientific_name)
    return df


def load_birdbase(df: pd.DataFrame) -> pd.DataFrame:
    """Select and normalize BIRDBASE's "Data" sheet (already read with header=1)."""
    out = df[list(BIRDBASE_COLUMNS)].rename(columns=BIRDBASE_COLUMNS)

    migratory_status = pd.Series(MigratoryStatus.UNKNOWN, index=df.index)
    for column, status in reversed(BIRDBASE_MIGRATION_FLAG_PRIORITY):
        flagged = df[column].notna() if column in df.columns else pd.Series(False, index=df.index)
        migratory_status = migratory_status.mask(flagged, status.value)
    out["migratory_status"] = migratory_status

    out["_join_key"] = out["scientific_name"].map(normalize_scientific_name)
    return out


def empty_birdbase_df() -> pd.DataFrame:
    """Zero-row frame with load_birdbase()'s output shape, for when the user
    hasn't downloaded birdbase.xlsx yet — lets the pipeline run without it."""
    columns = list(BIRDBASE_COLUMNS.values()) + ["migratory_status", "_join_key"]
    return pd.DataFrame(columns=columns)


def empty_avonet_df() -> pd.DataFrame:
    """Zero-row frame with load_avonet()'s output shape, for when the user
    hasn't downloaded avonet.xlsx yet — lets the pipeline run without it."""
    columns = list(AVONET_COLUMNS.values()) + ["_join_key"]
    return pd.DataFrame(columns=columns)


def load_avonet(df: pd.DataFrame) -> pd.DataFrame:
    """Select and normalize AVONET's "AVONET1_BirdLife" sheet — morphology only.

    Mass/Habitat/Migration/Trophic.* are present in the source but
    deliberately excluded: BIRDBASE is the single source of truth for those
    concepts (confirmed with the project owner), to avoid two disagreeing
    filterable fields for the same trait.
    """
    out = df[list(AVONET_COLUMNS)].rename(columns=AVONET_COLUMNS)
    out["_join_key"] = out["scientific_name"].map(normalize_scientific_name)
    return out


def _clean(value):
    """NaN-aware truthiness helper — pandas represents missing strings/objects
    as float('nan') after a left-join miss, and `nan or default` doesn't work
    (NaN is truthy in Python), so plain `or`-fallbacks silently keep NaN."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def _summarize(row: dict) -> str:
    habitat = _clean(row.get("primary_habitat")) or "an unspecified"
    diet = _clean(row.get("primary_diet")) or "a varied diet"
    status = MigratoryStatus(_clean(row.get("migratory_status")) or MigratoryStatus.UNKNOWN.value).value.replace(
        "_", " "
    )
    return (
        f"{row['common_name_en']} ({row['scientific_name']}) is a {status} species "
        f"found in {habitat} habitat, feeding mainly on {diet}."
    )


def merge_species_traits(
    species_list: list[dict],
    ioc_df: pd.DataFrame,
    birdbase_df: pd.DataFrame,
    avonet_df: pd.DataFrame,
) -> tuple[list[SpeciesTraits], dict]:
    """Left-join IOC/BIRDBASE/AVONET onto the Wikipedia species list.

    The Wikipedia list is the anchor — it defines "in scope." Join misses
    are expected (different taxonomic authorities disagree on species
    boundaries) and are non-fatal: reported in the returned report dict,
    not raised.
    """
    anchor = pd.DataFrame(species_list)
    anchor["_join_key"] = anchor["scientific_name"].map(normalize_scientific_name)

    merged = anchor.merge(
        ioc_df[["_join_key", "common_name_nl", "common_name_en"]],
        on="_join_key",
        how="left",
        suffixes=("", "_ioc"),
    )
    merged["ioc_matched"] = merged["common_name_nl"].notna()

    merged = merged.merge(
        birdbase_df.drop(columns=["scientific_name"]),
        on="_join_key",
        how="left",
    )
    merged["birdbase_matched"] = merged["primary_habitat"].notna() | merged["body_mass_g"].notna()

    merged = merged.merge(
        avonet_df.drop(columns=["scientific_name"]),
        on="_join_key",
        how="left",
        suffixes=("", "_avonet"),
    )
    merged["avonet_matched"] = merged["beak_length_mm"].notna()

    report = {
        "total_species": len(merged),
        "ioc_unmatched": sorted(merged.loc[~merged["ioc_matched"], "common_name"].tolist()),
        "birdbase_unmatched": sorted(merged.loc[~merged["birdbase_matched"], "common_name"].tolist()),
        "avonet_unmatched": sorted(merged.loc[~merged["avonet_matched"], "common_name"].tolist()),
    }

    results: list[SpeciesTraits] = []
    for _, row in merged.iterrows():
        # Left-join misses land as float('nan') for every column, including
        # string ones - pydantic v2 rejects a float for a `str | None` field
        # outright (no int/float->str coercion, unlike v1), so every NaN must
        # become a real None before any of this reaches SpeciesTraits(...).
        row_dict = {k: _clean(v) for k, v in row.to_dict().items()}
        # IOC's English name wins when available - it catches cases where
        # Wikipedia's article title diverges from the IOC-standard name;
        # Wikipedia's own common name is the fallback for IOC join misses.
        row_dict["common_name_en"] = _clean(row_dict.get("common_name_en")) or row_dict.get("common_name")
        row_dict["migratory_status"] = _clean(row_dict.get("migratory_status")) or MigratoryStatus.UNKNOWN.value
        row_dict["summary"] = _summarize(row_dict)
        row_dict["source_flags"] = SourceFlags(
            ioc_matched=bool(row_dict["ioc_matched"]),
            birdbase_matched=bool(row_dict["birdbase_matched"]),
            avonet_matched=bool(row_dict["avonet_matched"]),
        )
        results.append(SpeciesTraits(**{k: v for k, v in row_dict.items() if k in SpeciesTraits.model_fields}))

    return results, report
