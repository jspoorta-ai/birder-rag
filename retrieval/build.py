"""
Builds both retrieval backends from the committed ingestion outputs.

Run:
    uv run python -m retrieval.build

minsearch has no persistence - MinsearchIndex is cheap to rebuild in-process
each run (a few hundred ms for ~1000 docs), so there's nothing to "build" for
it ahead of time; this script's main job is populating the local Qdrant
store (`.qdrant_local/`, gitignored) once so later runs (e.g. the Day 2
evaluation script) don't re-embed everything from scratch.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from retrieval.minsearch_index import MinsearchIndex
from retrieval.qdrant_index import QdrantIndex
from retrieval.records import IndexedChunk, merge_chunks_with_traits


def load_records(
    chunks_path: Path = Path("data/birds_chunks.json"),
    traits_path: Path = Path("data/species_traits.json"),
) -> list[IndexedChunk]:
    chunks = json.loads(chunks_path.read_text(encoding="utf-8"))
    species_traits = json.loads(traits_path.read_text(encoding="utf-8"))
    return merge_chunks_with_traits(chunks, species_traits)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the minsearch and Qdrant retrieval indexes.")
    parser.add_argument("--chunks", type=Path, default=Path("data/birds_chunks.json"))
    parser.add_argument("--traits", type=Path, default=Path("data/species_traits.json"))
    parser.add_argument("--qdrant-path", type=str, default=".qdrant_local")
    parser.add_argument("--qdrant-url", type=str, default=None, help="Use a real Qdrant server instead of the embedded local store.")
    parser.add_argument("--rebuild", action="store_true", help="Force re-embedding even if the Qdrant collection already matches.")
    parser.add_argument("--demo-query", type=str, default="small brown bird with a rusty red cap in a hedge")
    args = parser.parse_args()

    records = load_records(args.chunks, args.traits)
    print(f"Loaded {len(records)} records ({sum(r.source == 'wikipedia_chunk' for r in records)} chunks, "
          f"{sum(r.source == 'species_summary' for r in records)} trait summaries).")

    print("Building minsearch index ...")
    minsearch_index = MinsearchIndex(records)

    print("Building Qdrant index (embedding via fastembed - first run downloads the model) ...")
    qdrant_index = QdrantIndex(path=args.qdrant_path, url=args.qdrant_url)
    qdrant_index.build(records, rebuild=args.rebuild)

    print(f"\nDemo query: {args.demo_query!r}")
    print("-- minsearch top 3 --")
    for r in minsearch_index.search(args.demo_query, limit=3):
        print(f"  {r.record.species} / {r.record.section}: {r.record.text[:90]}...")

    print("-- qdrant top 3 --")
    for r in qdrant_index.search(args.demo_query, limit=3):
        print(f"  [{r.score:.3f}] {r.record.species} / {r.record.section}: {r.record.text[:90]}...")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
