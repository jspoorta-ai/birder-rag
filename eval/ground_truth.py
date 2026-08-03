"""Synthetic ground-truth Q&A generation for retrieval/LLM evaluation.

For each indexed record, asks an LLM for a few realistic birder questions
that record would answer, producing (question, doc_id) pairs. Consumed by
eval/retrieval_eval.py for hit-rate/MRR, and reusable as eval/llm_eval.py's
question set too.

Run:
    uv run python -m eval.ground_truth
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel

from retrieval.build import load_records
from retrieval.records import IndexedChunk

DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_QUESTIONS_PER_RECORD = 3
DEFAULT_OUTPUT = Path("data/ground_truth.json")

SYSTEM_PROMPT = (
    "You write realistic questions a birder in the Netherlands might ask that "
    "the given PASSAGE would answer. Do not copy sentences verbatim from the "
    "passage. Vary style: some questions should describe what was observed "
    "without naming the species (as someone unsure what they saw would ask), "
    "others can ask directly about the named species. "
    'Return JSON: {"questions": ["...", ...]} with exactly the requested count.'
)


class GroundTruthItem(BaseModel):
    question: str
    doc_id: str
    species: str
    scientific_name: str
    source: str


def generate_questions(client: OpenAI, record: IndexedChunk, n: int, model: str) -> list[str]:
    response = client.chat.completions.create(
        model=model,
        response_format={"type": "json_object"},
        temperature=0.7,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"PASSAGE:\n{record.text}\n\nGenerate {n} questions."},
        ],
    )
    payload = json.loads(response.choices[0].message.content)
    return [q.strip() for q in payload.get("questions", []) if q.strip()][:n]


def build_ground_truth(
    records: list[IndexedChunk],
    *,
    n_questions: int = DEFAULT_QUESTIONS_PER_RECORD,
    model: str = DEFAULT_MODEL,
    max_workers: int = 10,
    client: OpenAI | None = None,
) -> tuple[list[GroundTruthItem], list[str]]:
    client = client or OpenAI()
    items: list[GroundTruthItem] = []
    failures: list[str] = []

    def _one(record: IndexedChunk) -> tuple[IndexedChunk, list[str] | None]:
        try:
            return record, generate_questions(client, record, n_questions, model)
        except Exception:  # noqa: BLE001 - API failures are expected and non-fatal here
            return record, None

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_one, r) for r in records]
        for i, future in enumerate(as_completed(futures), start=1):
            record, questions = future.result()
            if questions is None:
                failures.append(record.id)
                continue
            for question in questions:
                items.append(
                    GroundTruthItem(
                        question=question,
                        doc_id=record.id,
                        species=record.species,
                        scientific_name=record.scientific_name,
                        source=record.source,
                    )
                )
            if i % 50 == 0 or i == len(records):
                print(f"  [{i}/{len(records)}] generated ({len(items)} questions so far, {len(failures)} failures)")

    return items, failures


def main() -> int:
    load_dotenv()

    parser = argparse.ArgumentParser(description="Generate synthetic ground-truth Q&A for retrieval/LLM evaluation.")
    parser.add_argument("--limit", type=int, default=None, help="Cap number of records used (default: all).")
    parser.add_argument("--questions-per-record", type=int, default=DEFAULT_QUESTIONS_PER_RECORD)
    parser.add_argument("--model", type=str, default=DEFAULT_MODEL)
    parser.add_argument("--workers", type=int, default=10)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    records = load_records()
    if args.limit:
        records = records[: args.limit]
    print(f"Generating {args.questions_per_record} questions each for {len(records)} records ...")

    items, failures = build_ground_truth(
        records,
        n_questions=args.questions_per_record,
        model=args.model,
        max_workers=args.workers,
    )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as f:
        json.dump([item.model_dump() for item in items], f, ensure_ascii=False, indent=2)

    print(f"\nDone. {len(items)} ground-truth questions written to {args.output}.")
    if failures:
        print(f"  {len(failures)} records failed to generate questions (skipped): {failures[:10]}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
