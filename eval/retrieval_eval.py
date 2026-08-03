"""Retrieval evaluation: hit-rate and MRR for minsearch vs Qdrant vs hybrid.

Consumes data/ground_truth.json (see eval/ground_truth.py) - no OpenAI call
needed here, only the already-built retrieval indexes.

Run:
    uv run python -m eval.retrieval_eval
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from retrieval.base import RetrievalIndex
from retrieval.build import load_records
from retrieval.hybrid import HybridIndex
from retrieval.minsearch_index import MinsearchIndex
from retrieval.qdrant_index import QdrantIndex

DEFAULT_GROUND_TRUTH = Path("data/ground_truth.json")
DEFAULT_LIMIT = 5
DEFAULT_REPORT_OUTPUT = Path("data/retrieval_eval_report.txt")


def evaluate(index: RetrievalIndex, ground_truth: list[dict], limit: int) -> tuple[float, float]:
    """Hit-rate: fraction of questions whose known doc_id appears in the top-K.
    MRR: mean of 1/rank of that doc_id (0 if it doesn't appear)."""
    reciprocal_ranks = []
    for item in ground_truth:
        results = index.search(item["question"], limit=limit)
        doc_ids = [r.record.id for r in results]
        if item["doc_id"] in doc_ids:
            reciprocal_ranks.append(1.0 / (doc_ids.index(item["doc_id"]) + 1))
        else:
            reciprocal_ranks.append(0.0)

    n = len(ground_truth)
    hit_rate = sum(1 for rr in reciprocal_ranks if rr > 0) / n if n else 0.0
    mrr = sum(reciprocal_ranks) / n if n else 0.0
    return hit_rate, mrr


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate keyword/vector/hybrid retrieval via hit-rate and MRR.")
    parser.add_argument("--ground-truth", type=Path, default=DEFAULT_GROUND_TRUTH)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="Top-K results considered a hit.")
    parser.add_argument("--qdrant-path", type=str, default=".qdrant_local")
    parser.add_argument("--report-output", type=Path, default=DEFAULT_REPORT_OUTPUT)
    args = parser.parse_args()

    ground_truth = json.loads(args.ground_truth.read_text(encoding="utf-8"))
    print(f"Loaded {len(ground_truth)} ground-truth questions from {args.ground_truth}")

    records = load_records()
    print(f"Loaded {len(records)} indexed records")

    print("Building minsearch index ...")
    minsearch_index = MinsearchIndex(records)

    print("Building Qdrant index (embedding via fastembed) ...")
    qdrant_index = QdrantIndex(path=args.qdrant_path)
    qdrant_index.build(records)

    hybrid_index = HybridIndex(minsearch_index, qdrant_index)

    backends: dict[str, RetrievalIndex] = {
        "minsearch (keyword)": minsearch_index,
        "qdrant (vector)": qdrant_index,
        "hybrid (RRF)": hybrid_index,
    }

    lines = [f"Retrieval evaluation - top-{args.limit}, {len(ground_truth)} ground-truth questions", ""]
    print()
    for name, index in backends.items():
        hit_rate, mrr = evaluate(index, ground_truth, args.limit)
        line = f"{name:22s} hit_rate={hit_rate:.3f}  mrr={mrr:.3f}"
        print(line)
        lines.append(line)

    args.report_output.parent.mkdir(parents=True, exist_ok=True)
    args.report_output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nWritten to {args.report_output}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
