"""LLM-as-judge evaluation: compare the 'concise' vs 'detailed' RAG prompt
variants, holding the retriever fixed to Qdrant (the winner in
eval/retrieval_eval.py), so the only thing being compared is the prompt.

Samples ground-truth questions, generates both variants' answers for each,
then asks an LLM judge to pick a winner - answer order is randomized per
question to avoid position bias.

Run:
    uv run python -m eval.llm_eval
"""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

from rag.pipeline import answer_question
from retrieval.build import load_records
from retrieval.qdrant_index import QdrantIndex

DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_SAMPLE_SIZE = 30
DEFAULT_GROUND_TRUTH = Path("data/ground_truth.json")
DEFAULT_REPORT_OUTPUT = Path("data/llm_eval_report.txt")

JUDGE_SYSTEM_PROMPT = (
    "You are judging two candidate answers (A and B) to the same birding "
    "question, both grounded in the same retrieved context. Pick which answer "
    "is better for a beginner birder - clearer, more useful, appropriately "
    "confident. If truly equal, say tie. "
    'Return JSON: {"winner": "A"|"B"|"tie", "reason": "..."}'
)


def judge(client: OpenAI, question: str, answer_a: str, answer_b: str, model: str) -> tuple[str, str]:
    response = client.chat.completions.create(
        model=model,
        response_format={"type": "json_object"},
        temperature=0,
        messages=[
            {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
            {"role": "user", "content": f"QUESTION:\n{question}\n\nANSWER A:\n{answer_a}\n\nANSWER B:\n{answer_b}"},
        ],
    )
    payload = json.loads(response.choices[0].message.content)
    return payload.get("winner", "tie"), payload.get("reason", "")


def evaluate_one(client: OpenAI, index, question: str, model: str) -> tuple[str, str, str]:
    concise = answer_question(question, index, prompt_variant="concise", model=model, client=client)
    detailed = answer_question(question, index, prompt_variant="detailed", model=model, client=client)

    # Randomize A/B assignment so the judge can't learn a position bias.
    if random.random() < 0.5:
        label_a, label_b, text_a, text_b = "concise", "detailed", concise.answer, detailed.answer
    else:
        label_a, label_b, text_a, text_b = "detailed", "concise", detailed.answer, concise.answer

    winner_label, reason = judge(client, question, text_a, text_b, model)
    winner_variant = {"A": label_a, "B": label_b, "tie": "tie"}.get(winner_label, "tie")
    return question, winner_variant, reason


def main() -> int:
    load_dotenv()
    random.seed(42)

    parser = argparse.ArgumentParser(description="LLM-as-judge: concise vs detailed RAG prompt variants.")
    parser.add_argument("--ground-truth", type=Path, default=DEFAULT_GROUND_TRUTH)
    parser.add_argument("--sample-size", type=int, default=DEFAULT_SAMPLE_SIZE)
    parser.add_argument("--model", type=str, default=DEFAULT_MODEL)
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument("--qdrant-path", type=str, default=".qdrant_local")
    parser.add_argument("--report-output", type=Path, default=DEFAULT_REPORT_OUTPUT)
    args = parser.parse_args()

    ground_truth = json.loads(args.ground_truth.read_text(encoding="utf-8"))
    questions = [item["question"] for item in ground_truth]
    random.shuffle(questions)
    sample = questions[: args.sample_size]
    print(f"Judging {len(sample)} questions (concise vs detailed) ...")

    records = load_records()
    index = QdrantIndex(path=args.qdrant_path)
    index.build(records)

    client = OpenAI()
    results: list[tuple[str, str, str]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(evaluate_one, client, index, q, args.model) for q in sample]
        for i, future in enumerate(as_completed(futures), start=1):
            results.append(future.result())
            if i % 10 == 0 or i == len(sample):
                print(f"  [{i}/{len(sample)}] judged")

    tally = Counter(winner for _, winner, _ in results)

    lines = [f"LLM eval: concise vs detailed, {len(sample)} questions judged", ""]
    for variant in ("concise", "detailed", "tie"):
        line = f"{variant:10s} {tally.get(variant, 0)}"
        print(line)
        lines.append(line)

    lines.append("")
    for question, winner, reason in results:
        lines.append(f"[{winner}] {question}\n    {reason}")

    args.report_output.parent.mkdir(parents=True, exist_ok=True)
    args.report_output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nWritten to {args.report_output}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
