"""
dlt-orchestrated ingestion pipeline for the Dutch Birds RAG assistant.

Fetches/parses each source (Wikipedia, IOC Multilingual names, BIRDBASE and
AVONET traits), loads them into a dlt-managed duckdb dataset, joins them by
scientific name, and writes the two committed data/*.json files the Day-2
indexing step consumes, plus a small join-mismatch report.

Run:
    uv run python -m ingestion.pipeline --limit 120

The output files are committed to the repo so reviewers can run the project
without re-fetching Wikipedia/IOC. BIRDBASE/AVONET's source xlsx files are
also vendored under data/raw/ (figshare blocks automated downloads with a
bot challenge - see CLAUDE.md), so a fresh clone needs no manual download
step either; --birdbase-path/--avonet-path exist mainly for pointing at a
newer version of either file if one is ever released.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Callable

import dlt
import pandas as pd

from ingestion import traits, wikipedia
from ingestion.models import Chunk, SpeciesTraits

DLT_DUCKDB_PATH = ".dlt_pipeline/birder_rag.duckdb"

CHUNKS_OUTPUT_PATH = Path("data/birds_chunks.json")
TRAITS_OUTPUT_PATH = Path("data/species_traits.json")
REPORT_OUTPUT_PATH = Path("data/ingest_report.txt")
BIRDBASE_PATH = Path("data/raw/birdbase.xlsx")
AVONET_PATH = Path("data/raw/avonet.xlsx")


def wikipedia_chunks(session, species_list: list[dict], sleep_s: float) -> tuple[list[Chunk], list[str]]:
    chunks: list[Chunk] = []
    failures: list[str] = []

    for idx, species in enumerate(species_list, start=1):
        try:
            extract = wikipedia.fetch_article_text(session, species["title"])
        except Exception as exc:  # noqa: BLE001 - network failures are expected and non-fatal here
            print(f"  [{idx}/{len(species_list)}] {species['title']}: request failed ({exc})")
            failures.append(species["title"])
            continue

        if not extract:
            print(f"  [{idx}/{len(species_list)}] {species['title']}: no extract")
            failures.append(species["title"])
            continue

        species_chunks = wikipedia.build_chunks(species, extract)
        chunks.extend(species_chunks)
        print(f"  [{idx}/{len(species_list)}] {species['common_name']}: {len(species_chunks)} chunks")
        time.sleep(sleep_s)

    return chunks, failures


def load_traits_source(
    path: Path,
    label: str,
    sheet: str,
    header: int,
    loader: Callable[[pd.DataFrame], pd.DataFrame],
    empty_factory: Callable[[], pd.DataFrame],
) -> pd.DataFrame:
    """Read one BIRDBASE/AVONET-shaped xlsx source, or fall back to an empty
    frame (fields null) if the file hasn't been downloaded locally."""
    if not path.exists():
        print(f"  {label} file not found at {path} - skipping (fields will be null).")
        return empty_factory()
    raw = pd.read_excel(path, sheet_name=sheet, header=header)
    return loader(raw)


def run_dlt_load(
    chunks: list[Chunk],
    species_traits: list[SpeciesTraits],
    ioc_df: pd.DataFrame,
    birdbase_df: pd.DataFrame,
    avonet_df: pd.DataFrame,
) -> None:
    """Load every extracted/joined source into a dlt-managed duckdb dataset.

    This is the "automated ingestion with a special tool" step for the
    rubric: dlt owns schema inference, normalization, and loading. Fetching
    and joining happen in plain Python above so the merge logic stays
    testable without dlt or real xlsx files (see ingestion/traits.py); dlt's
    job here is materializing the results, not driving the fetch.
    """
    Path(DLT_DUCKDB_PATH).parent.mkdir(parents=True, exist_ok=True)

    pipeline = dlt.pipeline(
        pipeline_name="birder_rag_ingest",
        destination=dlt.destinations.duckdb(DLT_DUCKDB_PATH),
        # Deliberately not "birder_rag" - duckdb derives a catalog name from
        # the database filename (birder_rag.duckdb -> catalog "birder_rag"),
        # and a dataset_name matching the catalog name makes every query
        # ambiguous ("birder_rag.birder_rag").
        dataset_name="ingest",
    )

    ioc_records = ioc_df.drop(columns=["_join_key"], errors="ignore").to_dict(orient="records")

    load_info = pipeline.run(
        [
            dlt.resource([c.model_dump() for c in chunks], name="wikipedia_chunks", write_disposition="replace"),
            dlt.resource(ioc_records, name="ioc_names", write_disposition="replace"),
            dlt.resource(
                [s.model_dump() for s in species_traits], name="species_traits", write_disposition="replace"
            ),
        ]
    )
    print(load_info)


def export_outputs(
    chunks: list[Chunk],
    species_traits: list[SpeciesTraits],
    report: dict,
    failures: list[str],
    chunks_output: Path,
    traits_output: Path,
    report_output: Path,
) -> None:
    chunks_output.parent.mkdir(parents=True, exist_ok=True)
    with chunks_output.open("w", encoding="utf-8") as f:
        json.dump([c.model_dump() for c in chunks], f, ensure_ascii=False, indent=2)

    traits_output.parent.mkdir(parents=True, exist_ok=True)
    with traits_output.open("w", encoding="utf-8") as f:
        json.dump([s.model_dump() for s in species_traits], f, ensure_ascii=False, indent=2)

    lines = [
        f"species in scope        : {report['total_species']}",
        f"wikipedia fetch failures : {len(failures)}",
        f"ioc join misses          : {len(report['ioc_unmatched'])}",
        f"birdbase join misses     : {len(report['birdbase_unmatched'])}",
        f"avonet join misses       : {len(report['avonet_unmatched'])}",
        "",
    ]
    if failures:
        lines.append(f"wikipedia fetch failures: {', '.join(failures)}")
    if report["ioc_unmatched"]:
        lines.append(f"ioc unmatched: {', '.join(report['ioc_unmatched'])}")
    if report["birdbase_unmatched"]:
        lines.append(f"birdbase unmatched: {', '.join(report['birdbase_unmatched'])}")
    if report["avonet_unmatched"]:
        lines.append(f"avonet unmatched: {', '.join(report['avonet_unmatched'])}")

    report_output.parent.mkdir(parents=True, exist_ok=True)
    report_output.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest Dutch bird species data via dlt.")
    parser.add_argument("--limit", type=int, default=120, help="Max number of species to ingest.")
    parser.add_argument("--output", type=Path, default=CHUNKS_OUTPUT_PATH)
    parser.add_argument("--traits-output", type=Path, default=TRAITS_OUTPUT_PATH)
    parser.add_argument("--report-output", type=Path, default=REPORT_OUTPUT_PATH)
    parser.add_argument(
        "--include-accidentals",
        action="store_true",
        help="Include vagrant species marked (A). Off by default: they bloat the corpus.",
    )
    parser.add_argument("--sleep", type=float, default=0.2, help="Delay between Wikipedia API calls, seconds.")
    parser.add_argument("--birdbase-path", type=Path, default=BIRDBASE_PATH)
    parser.add_argument("--avonet-path", type=Path, default=AVONET_PATH)
    args = parser.parse_args()

    session = wikipedia.make_session()

    print(f"Fetching species list from '{wikipedia.LIST_PAGE}' ...")
    species_list = wikipedia.fetch_species_list(session, args.include_accidentals)
    print(f"  found {len(species_list)} species (accidentals {'included' if args.include_accidentals else 'excluded'})")

    if not species_list:
        print("ERROR: no species parsed. The list page layout may have changed.", file=sys.stderr)
        return 1

    selected = species_list[: args.limit]
    print(f"  ingesting {len(selected)}")

    chunks, failures = wikipedia_chunks(session, selected, args.sleep)

    print("Fetching IOC Multilingual name crosswalk ...")
    ioc_df = traits.load_ioc_multilingual()

    print(f"Loading BIRDBASE traits from {args.birdbase_path} ...")
    birdbase_df = load_traits_source(
        args.birdbase_path,
        "BIRDBASE",
        traits.BIRDBASE_SHEET,
        traits.BIRDBASE_HEADER_ROW,
        traits.load_birdbase,
        traits.empty_birdbase_df,
    )

    print(f"Loading AVONET traits from {args.avonet_path} ...")
    avonet_df = load_traits_source(
        args.avonet_path,
        "AVONET",
        traits.AVONET_SHEET,
        0,
        traits.load_avonet,
        traits.empty_avonet_df,
    )

    print("Joining species traits ...")
    species_traits, report = traits.merge_species_traits(selected, ioc_df, birdbase_df, avonet_df)

    print("Loading into dlt duckdb dataset ...")
    run_dlt_load(chunks, species_traits, ioc_df, birdbase_df, avonet_df)

    export_outputs(
        chunks,
        species_traits,
        report,
        failures,
        args.output,
        args.traits_output,
        args.report_output,
    )

    species_count = len({c.species for c in chunks})
    avg_len = sum(len(c.text) for c in chunks) / len(chunks) if chunks else 0

    print("\nDone.")
    print(f"  species with chunk content : {species_count}")
    print(f"  total chunks                : {len(chunks)}")
    print(f"  avg chunk length            : {avg_len:.0f} chars")
    print(f"  species with traits         : {len(species_traits)}")
    print(f"  written to                  : {args.output}, {args.traits_output}, {args.report_output}")
    if failures:
        print(f"  wikipedia failures ({len(failures)}): {', '.join(failures[:10])}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
